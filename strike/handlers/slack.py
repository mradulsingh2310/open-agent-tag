"""Slack event handlers — slim entry point that registers handlers.

The actual handler logic lives in:
  - slack_helpers.py  — pure utility functions
  - slack_events.py   — message handling, session loops, edits, cancels
  - slack_actions.py  — plan buttons, feedback modal, question modals
  - slack_context.py  — SlackAppContext dataclass

This module creates the Slack app, builds services, and wires up handlers.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp

from strike.agents.sdk_session import SDKSessionManager
from strike.common.config import Settings
from strike.common.session import get_session_manager
from strike.handlers.slack_context import SlackAppContext
from strike.handlers.slack_helpers import (
    _INTERRUPT_EMOJIS,
    _JAM_LINK_RE,
    _MENTION_RE,
    _extract_file_metadata,
    _is_already_processed,
    _should_handle_dm,
    _should_handle_jam_bug,
    _build_jam_bug_query,
    _fetch_plan_from_thread,
    _fetch_plan_by_walking_back,
    _fetch_thread_context_for_reply,
    _format_file_annotations,
    _IMAGE_MIME_TYPES,
)
from strike.handlers.slack_events import (
    _handle_query,
    _handle_edit,
    _handle_cancel_reaction,
    _run_session_loop,
    _respawn_after_cancel,
    _enqueue_message,
)
from strike.handlers.slack_actions import (
    handle_plan_proceed,
    handle_plan_feedback,
    handle_plan_show,
    handle_plan_cancel,
    handle_plan_feedback_modal,
    handle_question_open_modal,
    handle_question_submit_modal,
    handle_question_skip_modal,
)
from strike.services.git_ops import GitOpsService
from strike.services.session_store import SessionStore
from strike.services.team_auth import TeamAuth
from strike.services.worktree import WorktreeManager
from strike.tools.dispatcher import ToolDispatcher
from strike.tools.mcp_server import create_strike_mcp_server

log = logging.getLogger("strike.slack")


# ── Boot ─────────────────────────────────────────────────────────────

async def start_slack(
    config: Settings,
    *,
    repo_manager,
    memory,
    confluence_client=None,
    figma_client=None,
    github_client=None,
    worktree_manager: WorktreeManager | None = None,
    git_ops: GitOpsService | None = None,
    slack_context_client=None,
) -> None:
    """Boot the Slack app and start listening via Socket Mode."""
    app = AsyncApp(token=config.slack_bot_token)

    auth_response = await app.client.auth_test()
    bot_user_id: str = auth_response["user_id"]

    # Build optional service clients
    jam_client = None
    if config.jam_api_key:
        from strike.services.jam.client import JamClient
        jam_client = JamClient(api_key=config.jam_api_key)

    grafana_client = None
    if config.grafana_url and config.grafana_token:
        from strike.services.grafana.client import GrafanaClient
        grafana_client = GrafanaClient(
            url=config.grafana_url, token=config.grafana_token
        )

    lucid_client = None
    if config.lucid_api_key:
        from strike.services.lucid.client import LucidClient
        lucid_client = LucidClient(api_key=config.lucid_api_key)

    dispatcher = ToolDispatcher(
        repo_manager=repo_manager,
        confluence_client=confluence_client,
        figma_client=figma_client,
        memory=memory,
        github_client=github_client,
        slack_context_client=slack_context_client,
        jam_client=jam_client,
        grafana_client=grafana_client,
        lucid_client=lucid_client,
    )

    mcp_server = create_strike_mcp_server(
        dispatcher,
        worktree_manager=worktree_manager,
        git_ops=git_ops,
    )

    # Initialize persistent session store
    from pathlib import Path
    db_path = config.session_db_path or str(Path.home() / ".strike" / "sessions.db")
    session_store = SessionStore(db_path)
    await session_store.init()

    sdk_manager = SDKSessionManager(session_store=session_store)

    # Initialize TeamAuth for coding feature authorization
    team_auth: TeamAuth | None = None
    if config.allowed_coding_usergroup_id:
        from slack_sdk.web.async_client import AsyncWebClient
        team_client = AsyncWebClient(token=config.slack_bot_token)
        team_auth = TeamAuth(
            client=team_client,
            usergroup_name=config.allowed_coding_usergroup_id,
        )
        await team_auth.initialize()
        if team_auth.is_configured:
            log.info(
                "TeamAuth enabled: %d members in @%s",
                team_auth.member_count,
                config.allowed_coding_usergroup_id,
            )
        else:
            log.warning(
                "TeamAuth usergroup '%s' not found - coding features available to all",
                config.allowed_coding_usergroup_id,
            )

    # Build shared context
    ctx = SlackAppContext(
        bot_user_id=bot_user_id,
        config=config,
        dispatcher=dispatcher,
        sdk_manager=sdk_manager,
        mcp_server=mcp_server,
        worktree_manager=worktree_manager,
        repo_manager=repo_manager,
        team_auth=team_auth,
        session_store=session_store,
    )

    # Start background cleanup task for idle sessions
    async def _cleanup_loop():
        while True:
            await asyncio.sleep(300)
            try:
                session_mgr = get_session_manager()
                active_threads: set[str] = set()
                for ts, task in session_mgr._active_tasks.items():
                    if not task.done():
                        active_threads.add(ts)

                await sdk_manager.cleanup_idle(
                    ttl_seconds=3600,
                    skip_threads=active_threads,
                )
                if worktree_manager:
                    await worktree_manager.cleanup_stale(
                        ttl_seconds=3600,
                        skip_task_ids=active_threads,
                        session_manager=sdk_manager,
                    )
                if session_store:
                    ttl_secs = config.session_ttl_days * 86400
                    await session_store.cleanup(ttl_secs)
            except Exception:
                log.warning("Cleanup cycle failed", exc_info=True)

    asyncio.create_task(_cleanup_loop())

    # ── Event handlers ───────────────────────────────────────────

    @app.event("app_mention")
    async def _mention(event: dict[str, Any], say, client) -> None:
        if _is_already_processed(event.get("ts", "")):
            return
        raw_text = event.get("text", "")
        user_query = _MENTION_RE.sub("", raw_text).strip()
        files = _extract_file_metadata(event)
        await _handle_query(
            user_query=user_query,
            channel=event["channel"],
            ts=event["ts"],
            thread_ts=event.get("thread_ts", event["ts"]),
            say=say,
            client=client,
            ctx=ctx,
            repo_manager=repo_manager,
            user_id=event.get("user"),
            team_id=event.get("team"),
            files=files or None,
        )

    @app.event("message")
    async def _dm(event: dict[str, Any], say, client) -> None:
        if _should_handle_dm(event, bot_user_id):
            if _is_already_processed(event.get("ts", "")):
                return
            raw_text = event.get("text", "")
            user_query = _MENTION_RE.sub("", raw_text).strip()
            files = _extract_file_metadata(event)
            await _handle_query(
                user_query=user_query,
                channel=event["channel"],
                ts=event["ts"],
                thread_ts=event.get("thread_ts", event["ts"]),
                say=say,
                client=client,
                ctx=ctx,
                repo_manager=repo_manager,
                user_id=event.get("user"),
                team_id=event.get("team"),
                files=files or None,
            )
            return

        if _should_handle_jam_bug(event, config):
            if _is_already_processed(event.get("ts", "")):
                return
            text = event.get("text", "")
            jam_url = _JAM_LINK_RE.search(text).group(0)
            channel = event["channel"]
            ts = event["ts"]
            thread_ts = event.get("thread_ts", ts)

            await client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=":mag: Bug detected via Jam.dev — investigating and working on a fix...",
            )

            bug_query = _build_jam_bug_query(jam_url, text)
            await _handle_query(
                user_query=bug_query,
                channel=channel,
                ts=ts,
                thread_ts=thread_ts,
                say=say,
                client=client,
                ctx=ctx,
                repo_manager=repo_manager,
                user_id=event.get("user"),
                team_id=event.get("team"),
            )

    @app.event("reaction_added")
    async def _reaction(event: dict[str, Any], client, **kwargs) -> None:
        reaction = event.get("reaction", "")
        log.info("[REACTION] Received reaction: %s", reaction)
        user = event.get("user", "unknown")
        if user == bot_user_id:
            return
        if reaction in _INTERRUPT_EMOJIS:
            await _handle_cancel_reaction(event, client, ctx)

    @app.event({"type": "message", "subtype": "message_changed"})
    async def _message_changed(event: dict[str, Any], client) -> None:
        await _handle_edit(event, client, ctx, repo_manager=repo_manager)

    # ── Plan mode button actions ─────────────────────────────────

    @app.action("plan_proceed")
    async def _plan_proceed(ack, body, client) -> None:
        await handle_plan_proceed(ack, body, client, ctx)

    @app.action("plan_feedback")
    async def _plan_feedback(ack, body, client) -> None:
        await handle_plan_feedback(ack, body, client, ctx)

    @app.action("plan_show")
    async def _plan_show(ack, body, client) -> None:
        await handle_plan_show(ack, body, client, ctx)

    @app.action("plan_cancel")
    async def _plan_cancel(ack, body, client) -> None:
        await handle_plan_cancel(ack, body, client, ctx)

    @app.view("plan_feedback_modal")
    async def _plan_feedback_modal(ack, body, client) -> None:
        await handle_plan_feedback_modal(ack, body, client, ctx)

    # ── Question action handlers ─────────────────────────────────

    @app.action("question_open_modal")
    async def _question_open(ack, body, client) -> None:
        await handle_question_open_modal(ack, body, client, ctx)

    @app.view("question_submit_modal")
    async def _question_submit(ack, body, client, view) -> None:
        await handle_question_submit_modal(ack, body, client, view, ctx)

    @app.view_closed("question_submit_modal")
    async def _question_skip(ack, body, client, view) -> None:
        await handle_question_skip_modal(ack, body, client, view, ctx)

    handler = AsyncSocketModeHandler(app, config.slack_app_token)
    await handler.start_async()
