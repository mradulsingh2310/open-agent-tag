"""Slack event handlers — routes messages to Claude Agent SDK sessions."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict
from typing import Any

from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp

from strike.agents.sdk_session import SDKSessionManager
from strike.common.config import Settings
from strike.common.flags import MessageFlags, parse_message_flags
from strike.common.models import QueuedMessage
from strike.common.session import get_session_manager
from strike.handlers.agent_runner import run_agent_session
from strike.services.git_ops import GitOpsService
from strike.services.worktree import WorktreeManager
from strike.tools.mcp_server import create_strike_mcp_server
from strike.tools.dispatcher import ToolDispatcher

log = logging.getLogger("strike.slack")

# ── Constants ────────────────────────────────────────────────────────

_PROCESSED_EVENTS: OrderedDict[str, float] = OrderedDict()
_TTL_SECONDS = 300

_HOURGLASS_REACTION = "hourglass_flowing_sand"
_MENTION_RE = re.compile(r"<@[A-Z0-9]+>\s*")

# ── Module-level state (initialized via start_slack) ─────────────────

_sdk_manager: SDKSessionManager | None = None
_mcp_server: Any = None
_config: Settings | None = None
_worktree_manager: WorktreeManager | None = None
_repo_manager: Any = None


# ── Event dedup ──────────────────────────────────────────────────────


def _is_already_processed(event_ts: str) -> bool:
    now = time.time()
    expired = [ts for ts, t in _PROCESSED_EVENTS.items() if now - t > _TTL_SECONDS]
    for ts in expired:
        del _PROCESSED_EVENTS[ts]

    if event_ts in _PROCESSED_EVENTS:
        return True

    _PROCESSED_EVENTS[event_ts] = now
    return False


# ── DM filter ────────────────────────────────────────────────────────


def _should_handle_dm(event: dict[str, Any], bot_user_id: str) -> bool:
    """Return True if this DM should be handled by the message handler.

    Messages that contain a bot mention are left for the app_mention
    handler instead.  This check MUST run before _is_already_processed
    so that skipped messages don't poison the dedup cache and block
    the app_mention handler from firing on the same ts.
    """
    if event.get("channel_type", "") not in ("im", "mpim"):
        return False
    if event.get("bot_id") or event.get("subtype"):
        return False
    if f"<@{bot_user_id}>" in event.get("text", ""):
        return False
    return True


# ── Plan text helpers ────────────────────────────────────────────────


async def _fetch_plan_from_thread(
    client, channel: str, thread_ts: str, button_message_ts: str
) -> str | None:
    """Fetch the plan = the bot message immediately before the button message."""
    result = await client.conversations_replies(
        channel=channel,
        ts=thread_ts,
        limit=100,
    )
    messages = result.get("messages", [])

    for i, msg in enumerate(messages):
        if msg.get("ts") == button_message_ts:
            if i > 0:
                return messages[i - 1].get("text", "")
            break
    return None


async def _fetch_plan_by_walking_back(
    client, channel: str, thread_ts: str, bot_user_id: str | None
) -> str | None:
    """Walk backwards in thread to find the plan message (last substantial bot msg)."""
    result = await client.conversations_replies(
        channel=channel,
        ts=thread_ts,
        limit=100,
    )
    messages = result.get("messages", [])
    for msg in reversed(messages):
        is_bot = msg.get("bot_id") or msg.get("user") == bot_user_id
        if not is_bot:
            continue
        text = msg.get("text", "")
        # Skip button-only messages
        if text == "Do you want to implement this plan?":
            continue
        if text:
            return text
    return None


# ── Core message handling ────────────────────────────────────────────


async def _handle_query(
    *,
    user_query: str,
    channel: str,
    ts: str,
    thread_ts: str,
    bot_user_id: str | None,
    say,
    client,
    config: Settings,
    dispatcher: ToolDispatcher,
    repo_manager: Any = None,
) -> None:
    """Shared entry point for handling a user query from any Slack surface."""
    if not user_query:
        await say(
            text="Hey! Ask me a question and I'll search code, docs, and designs for you.",
            thread_ts=thread_ts,
        )
        return

    session_manager = get_session_manager()

    # If there's an active task for this thread, queue the message
    if await session_manager.is_active(thread_ts):
        await _enqueue_message(
            session_manager=session_manager,
            user_query=user_query,
            channel=channel,
            ts=ts,
            thread_ts=thread_ts,
            user_id=bot_user_id or "",
            client=client,
        )
        return

    if _sdk_manager is None or _mcp_server is None:
        log.error("SDK manager not initialized — ignoring query")
        return

    # Parse flags from the message
    flags = parse_message_flags(user_query)
    clean_query = flags.raw_query or user_query

    # Handle --exit-plan: destroy old session, create fresh one with plan
    prev_session_id: str | None = None
    if flags.exit_plan:
        session = _sdk_manager.get_session(thread_ts)
        if session is not None and session.plan_mode:
            plan_text = await _fetch_plan_by_walking_back(
                client, channel, thread_ts, bot_user_id
            )
            prev_session_id = session.session_id

            # Destroy old session
            await _sdk_manager.cancel(thread_ts)

            # Build new query with plan context
            if plan_text:
                clean_query = (
                    f"## Approved Plan\n\n{plan_text}\n\n---\n\n"
                    f"Implement this plan now.\n\n{clean_query}"
                )
            else:
                clean_query = (
                    "Plan approved. Proceed with implementation.\n\n" + clean_query
                )
            flags = MessageFlags()  # Reset flags — no plan_mode

    task = asyncio.create_task(
        run_agent_session(
            user_query=clean_query,
            flags=flags,
            channel=channel,
            thread_ts=thread_ts,
            bot_user_id=bot_user_id,
            config=config,
            client=client,
            session_manager=session_manager,
            sdk_manager=_sdk_manager,
            mcp_server=_mcp_server,
            worktree_root=_worktree_manager.WORKTREE_ROOT
            if _worktree_manager
            else None,
            worktree_manager=_worktree_manager,
            prev_session_id=prev_session_id,
            repo_manager=repo_manager or _repo_manager,
        )
    )
    session_manager.register_session(thread_ts, task)


async def _enqueue_message(
    *,
    session_manager,
    user_query: str,
    channel: str,
    ts: str,
    thread_ts: str,
    user_id: str,
    client,
) -> None:
    queued_msg = QueuedMessage(
        text=user_query,
        user_id=user_id,
        ts=ts,
        channel=channel,
    )
    queue_size = await session_manager.enqueue(thread_ts, queued_msg)

    try:
        await client.reactions_add(
            channel=channel, timestamp=ts, name=_HOURGLASS_REACTION
        )
    except Exception:
        log.debug("Failed to add hourglass reaction")

    try:
        await client.chat_postEphemeral(
            channel=channel,
            user=user_id,
            text=f"Message queued (position: {queue_size})",
        )
    except Exception:
        log.debug("Failed to post ephemeral confirmation")


# ── Cancel via emoji reaction ────────────────────────────────────────


async def _handle_cancel_reaction(event: dict[str, Any], client) -> None:
    """Handle reaction to cancel an active session."""
    item = event.get("item", {})
    channel = item.get("channel", "")
    thread_ts = item.get("ts", "")

    if not thread_ts or not channel:
        return

    if _sdk_manager is None:
        return

    session = _sdk_manager.get_session(thread_ts)
    if session is None:
        return

    log.info("Cancel requested via reaction for thread %s", thread_ts)
    await _sdk_manager.cancel(thread_ts)

    if _worktree_manager is not None:
        try:
            await _worktree_manager.cleanup_task(thread_ts)
        except Exception:
            log.warning("Failed to cleanup worktrees for %s", thread_ts, exc_info=True)

    await client.chat_postMessage(
        channel=channel,
        thread_ts=thread_ts,
        text="Task cancelled. Worktree cleaned up.",
    )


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
    global _sdk_manager, _mcp_server, _config, _worktree_manager, _repo_manager

    app = AsyncApp(token=config.slack_bot_token)

    auth_response = await app.client.auth_test()
    bot_user_id: str = auth_response["user_id"]

    # Build the tool dispatcher (still used by MCP server internally)
    dispatcher = ToolDispatcher(
        repo_manager=repo_manager,
        confluence_client=confluence_client,
        figma_client=figma_client,
        memory=memory,
        github_client=github_client,
        slack_context_client=slack_context_client,
    )

    # Create the MCP server wrapping all tools
    _mcp_server = create_strike_mcp_server(
        dispatcher,
        worktree_manager=worktree_manager,
        git_ops=git_ops,
    )

    # Initialize SDK session manager
    _sdk_manager = SDKSessionManager()
    _config = config
    _worktree_manager = worktree_manager
    _repo_manager = repo_manager

    # Start background cleanup task for idle sessions
    async def _cleanup_loop():
        while True:
            await asyncio.sleep(300)  # every 5 minutes
            try:
                session_mgr = get_session_manager()

                # Get threads with active tasks (NEVER clean these up)
                active_threads: set[str] = set()
                for ts, task in session_mgr._active_tasks.items():
                    if not task.done():
                        active_threads.add(ts)

                await _sdk_manager.cleanup_idle(
                    ttl_seconds=3600,
                    skip_threads=active_threads,
                )
                if _worktree_manager:
                    await _worktree_manager.cleanup_stale(
                        ttl_seconds=3600,
                        skip_task_ids=active_threads,
                        session_manager=_sdk_manager,
                    )
            except Exception:
                log.warning("Cleanup cycle failed", exc_info=True)

    asyncio.create_task(_cleanup_loop())

    # ── Event handlers ───────────────────────────────────────────

    @app.event("app_mention")
    async def handle_mention(event: dict[str, Any], say, client) -> None:
        if _is_already_processed(event.get("ts", "")):
            return
        raw_text = event.get("text", "")
        user_query = _MENTION_RE.sub("", raw_text).strip()
        await _handle_query(
            user_query=user_query,
            channel=event["channel"],
            ts=event["ts"],
            thread_ts=event.get("thread_ts", event["ts"]),
            bot_user_id=bot_user_id,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
            repo_manager=repo_manager,
        )

    @app.event("message")
    async def handle_dm(event: dict[str, Any], say, client) -> None:
        if not _should_handle_dm(event, bot_user_id):
            return
        if _is_already_processed(event.get("ts", "")):
            return
        raw_text = event.get("text", "")
        user_query = _MENTION_RE.sub("", raw_text).strip()
        await _handle_query(
            user_query=user_query,
            channel=event["channel"],
            ts=event["ts"],
            thread_ts=event.get("thread_ts", event["ts"]),
            bot_user_id=bot_user_id,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
            repo_manager=repo_manager,
        )

    @app.event("reaction_added")
    async def handle_reaction(event: dict[str, Any], client, **kwargs) -> None:
        if event.get("reaction") == "x":
            await _handle_cancel_reaction(event, client)

    # ── Plan mode button actions ─────────────────────────────────

    @app.action("plan_proceed")
    async def handle_plan_proceed(ack, body, client) -> None:
        await ack()
        if _sdk_manager is None or _mcp_server is None:
            return
        channel = body["channel"]["id"]
        thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]
        button_message_ts = body["message"]["ts"]

        # 1. Fetch the plan (message right before the button message)
        plan_text = await _fetch_plan_from_thread(
            client, channel, thread_ts, button_message_ts
        )
        if not plan_text:
            await client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=":warning: Could not find the plan message. Please try again.",
            )
            return

        # 2. Get prev session ID for worktree inheritance
        old_session = _sdk_manager.get_session(thread_ts)
        prev_session_id = old_session.session_id if old_session else None

        # 3. Destroy old session (clear context)
        await _sdk_manager.cancel(thread_ts)

        # 4. Post confirmation
        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text=":white_check_mark: Plan approved. Starting fresh implementation session.",
        )

        # 5. Create new session with plan as first message
        impl_query = (
            f"## Approved Plan\n\n{plan_text}\n\n---\n\nImplement this plan now."
        )

        session_manager = get_session_manager()
        task = asyncio.create_task(
            run_agent_session(
                user_query=impl_query,
                flags=MessageFlags(),
                channel=channel,
                thread_ts=thread_ts,
                bot_user_id=bot_user_id,
                config=config,
                client=client,
                session_manager=session_manager,
                sdk_manager=_sdk_manager,
                mcp_server=_mcp_server,
                worktree_root=_worktree_manager.WORKTREE_ROOT
                if _worktree_manager
                else None,
                worktree_manager=_worktree_manager,
                prev_session_id=prev_session_id,
                repo_manager=_repo_manager,
            )
        )
        session_manager.register_session(thread_ts, task)

    @app.action("plan_feedback")
    async def handle_plan_feedback(ack, body, client) -> None:
        await ack()
        channel = body["channel"]["id"]
        user_id = body["user"]["id"]
        thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]

        await client.chat_postEphemeral(
            channel=channel,
            user=user_id,
            thread_ts=thread_ts,
            text="Type your feedback in this thread. I'll revise the plan based on it.",
        )

    @app.action("plan_show")
    async def handle_plan_show(ack, body, client) -> None:
        await ack()
        if _sdk_manager is None or _mcp_server is None:
            return
        channel = body["channel"]["id"]
        thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]

        session = _sdk_manager.get_session(thread_ts)
        if session is None:
            return

        session_manager = get_session_manager()
        task = asyncio.create_task(
            run_agent_session(
                user_query="Present the updated plan incorporating the feedback.",
                flags=MessageFlags(plan_mode=True),
                channel=channel,
                thread_ts=thread_ts,
                bot_user_id=bot_user_id,
                config=config,
                client=client,
                session_manager=session_manager,
                sdk_manager=_sdk_manager,
                mcp_server=_mcp_server,
                worktree_root=_worktree_manager.WORKTREE_ROOT
                if _worktree_manager
                else None,
                repo_manager=_repo_manager,
            )
        )
        session_manager.register_session(thread_ts, task)

    @app.action("plan_cancel")
    async def handle_plan_cancel(ack, body, client) -> None:
        await ack()
        channel = body["channel"]["id"]
        thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]

        if _sdk_manager:
            await _sdk_manager.cancel(thread_ts)

        if _worktree_manager:
            try:
                await _worktree_manager.cleanup_task(thread_ts)
            except Exception:
                log.warning(
                    "Failed to cleanup worktrees for %s", thread_ts, exc_info=True
                )

        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text="Plan cancelled. Session ended.",
        )

    handler = AsyncSocketModeHandler(app, config.slack_app_token)
    await handler.start_async()
