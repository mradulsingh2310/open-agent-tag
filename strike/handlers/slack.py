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
from strike.handlers.plan_buttons import (
    build_proceed_selected_blocks,
    build_cancelled_blocks,
    build_feedback_selected_blocks,
    build_feedback_submitted_blocks,
    build_feedback_modal,
)
from strike.handlers.question_blocks import build_answered_blocks, build_question_modal
from strike.handlers.question_registry import QuestionRegistry
from strike.services.git_ops import GitOpsService
from strike.services.session_store import SessionStore
from strike.services.team_auth import TeamAuth
from strike.services.worktree import WorktreeManager
from strike.tools.mcp_server import create_strike_mcp_server
from strike.tools.dispatcher import ToolDispatcher

log = logging.getLogger("strike.slack")

# ── Constants ────────────────────────────────────────────────────────

_PROCESSED_EVENTS: OrderedDict[str, float] = OrderedDict()
_TTL_SECONDS = 300

_HOURGLASS_REACTION = "hourglass_flowing_sand"
_MENTION_RE = re.compile(r"<@[A-Z0-9]+>\s*")
_JAM_LINK_RE = re.compile(r"https?://jam\.dev/s/[\w-]+")

# Emojis that trigger session interrupt (cross/cancel variants)
_INTERRUPT_EMOJIS = {"x", "heavy_multiplication_x", "cross_mark", "❌"}

# ── Module-level state (initialized via start_slack) ─────────────────

_sdk_manager: SDKSessionManager | None = None
_mcp_server: Any = None
_config: Settings | None = None
_worktree_manager: WorktreeManager | None = None
_repo_manager: Any = None
_team_auth: TeamAuth | None = None
_session_store: SessionStore | None = None


# ── File attachment helpers ───────────────────────────────────────────

_IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}

_MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB


def _extract_file_metadata(event: dict[str, Any]) -> list[dict]:
    """Pull file metadata from a Slack event's ``files`` array."""
    raw_files = event.get("files", [])
    files = []
    for f in raw_files:
        files.append({
            "id": f.get("id", ""),
            "name": f.get("name", "unknown"),
            "mimetype": f.get("mimetype", ""),
            "size": f.get("size", 0),
            "filetype": f.get("filetype", ""),
        })
    return files


def _format_file_annotations(files: list[dict]) -> str:
    """Format file metadata as a text block the agent can read."""
    if not files:
        return ""

    lines = ["**Attached Files:**"]
    has_images = False
    for f in files:
        mimetype = f["mimetype"]
        name = f["name"]
        size_kb = f["size"] / 1024
        file_id = f["id"]
        is_image = mimetype in _IMAGE_MIME_TYPES
        too_large = f["size"] > _MAX_FILE_SIZE_BYTES

        if is_image:
            has_images = True
            tag = "image"
        else:
            tag = "file"

        size_str = f"{size_kb:.0f} KB" if size_kb < 1024 else f"{size_kb / 1024:.1f} MB"
        warn = " **⚠ TOO LARGE**" if too_large else ""
        lines.append(f"- [{tag}] `{name}` ({mimetype}, {size_str}, file_id: `{file_id}`){warn}")

    lines.append("")
    if has_images:
        lines.append("Use `fetch_slack_image` to view images. Use `fetch_slack_file` to download files to the worktree.")
    else:
        lines.append("Use `fetch_slack_file` to download files to the worktree.")

    return "\n".join(lines)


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
    if event.get("bot_id"):
        return False
    # Allow file_share subtype so images/files in DMs are handled
    subtype = event.get("subtype", "")
    if subtype and subtype != "file_share":
        return False
    if f"<@{bot_user_id}>" in event.get("text", ""):
        return False
    return True


# ── Jam.dev bug-report helpers ──────────────────────────────────────


def _should_handle_jam_bug(event: dict[str, Any], config: Settings) -> bool:
    """Return True if this message is a Jam bug report in the configured channel."""
    if not config.bug_report_channel_id:
        return False
    if event.get("channel") != config.bug_report_channel_id:
        return False
    if event.get("bot_id") or event.get("subtype"):
        return False
    text = event.get("text", "")
    return bool(_JAM_LINK_RE.search(text))


def _build_jam_bug_query(jam_url: str, original_text: str) -> str:
    """Build the synthetic query that triggers the bug-fix workflow."""
    return (
        "[BUG-FIX AUTOMATION]\n\n"
        "A bug has been reported via Jam.dev. Investigate, fix, and raise a PR.\n\n"
        f"**Jam Recording**: {jam_url}\n"
        f"**Reporter's Message**: {original_text}\n\n"
        "Follow the bug-fix workflow in your system prompt. --model opus"
    )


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


async def _fetch_thread_context_for_reply(
    client, channel: str, thread_ts: str, current_ts: str, limit: int = 10
) -> str | None:
    """Fetch thread messages before the current message to provide context.

    Args:
        client: Slack API client
        channel: Channel ID
        thread_ts: Thread parent timestamp
        current_ts: Current message timestamp (to stop before this message)
        limit: Maximum number of messages to fetch

    Returns:
        Formatted thread context string or None if no context available
    """
    try:
        result = await client.conversations_replies(
            channel=channel,
            ts=thread_ts,
            limit=100,  # Fetch enough to find messages before current
        )
        messages = result.get("messages", [])

        # Find current message index
        current_idx = None
        for i, msg in enumerate(messages):
            if msg.get("ts") == current_ts:
                current_idx = i
                break

        if current_idx is None or current_idx == 0:
            return None  # No messages before current

        # Get messages before current (up to limit)
        context_messages = messages[:current_idx]
        if len(context_messages) > limit:
            context_messages = context_messages[-limit:]

        # Format messages
        formatted = []
        for msg in context_messages:
            text = msg.get("text", "").strip()
            if not text:
                continue
            # Skip button-only bot messages
            if text == "Do you want to implement this plan?":
                continue
            # Skip bot metadata messages
            if text.startswith(":mag: Bug detected"):
                continue

            user_id = msg.get("user") or "unknown"
            # Resolve user mention for display
            user_display = f"<@{user_id}>" if user_id != "unknown" else "unknown"
            entry = f"{user_display}: {text}"

            # Append file attachment summaries from thread messages
            msg_files = msg.get("files", [])
            if msg_files:
                file_parts = []
                for f in msg_files:
                    ftype = f.get("mimetype", "")
                    fname = f.get("name", "unknown")
                    fid = f.get("id", "")
                    file_parts.append(f"[{ftype}] {fname} (id: {fid})")
                entry += " | Attachments: " + ", ".join(file_parts)

            formatted.append(entry)

        if not formatted:
            return None

        return "\n\n".join(formatted)

    except Exception:
        log.debug("Failed to fetch thread context for reply", exc_info=True)
        return None


# ── Session loop + edit helpers ──────────────────────────────────────


async def _run_session_loop(
    *,
    initial_query: str,
    session_manager,
    **session_kwargs,
) -> None:
    """Run a query then drain the queue, reusing the same SDK session."""
    query = initial_query
    while True:
        task = asyncio.create_task(
            run_agent_session(
                user_query=query,
                session_manager=session_manager,
                **session_kwargs,
            )
        )
        session_manager.register_session(session_kwargs["thread_ts"], task)
        await task  # unregister_session fires here; queue is NOT cleared

        queued = await session_manager.dequeue_all(session_kwargs["thread_ts"])
        if not queued:
            break
        query = queued[0].text
        for msg in queued[1:]:
            await session_manager.enqueue(session_kwargs["thread_ts"], msg)

    await session_manager.clear_queue(session_kwargs["thread_ts"])


async def _respawn_after_cancel(
    thread_ts: str,
    session_manager,
    **session_kwargs,
) -> None:
    """Wait for the cancelled task to finish, then drain the queue."""
    existing_task = session_manager._active_tasks.get(thread_ts)
    if existing_task:
        try:
            await asyncio.wait_for(asyncio.shield(existing_task), timeout=5.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    queued = await session_manager.dequeue_all(thread_ts)
    if not queued:
        return

    initial_query = queued[0].text
    for msg in queued[1:]:
        await session_manager.enqueue(thread_ts, msg)

    await _run_session_loop(
        initial_query=initial_query,
        session_manager=session_manager,
        **session_kwargs,
    )


async def _handle_edit(
    event: dict[str, Any],
    client,
    bot_user_id: str | None,
    config: Settings,
    dispatcher,
    repo_manager: Any,
) -> None:
    """Handle message_changed events where @Strike is mentioned."""
    message = event.get("message", {})
    prev = event.get("previous_message", {})

    new_text = message.get("text", "")
    old_text = prev.get("text", "")
    original_ts = message.get("ts", "")
    thread_ts = message.get("thread_ts") or original_ts
    channel = event.get("channel", "")
    user_id = message.get("user", "")

    try:
        edit_ts = float(event.get("event_ts", time.time()))
        orig_ts_float = float(original_ts) if original_ts else edit_ts
    except (ValueError, TypeError):
        return

    # Only handle if @Strike is mentioned in the new text
    if not bot_user_id or f"<@{bot_user_id}>" not in new_text:
        return

    # Ignore edits made more than 10 minutes after the original message
    if (edit_ts - orig_ts_float) > 600:
        return

    clean_new = _MENTION_RE.sub("", new_text).strip()
    clean_old = _MENTION_RE.sub("", old_text).strip()
    edit_msg = f"[EDIT] Original: '{clean_old}' → Updated: '{clean_new}'"

    # Include file annotations from edited message
    files = _extract_file_metadata(message)
    if files:
        annotation = _format_file_annotations(files)
        if annotation:
            edit_msg = f"{annotation}\n\n---\n\n{edit_msg}"

    # If this is a reply in a thread, fetch context for edited messages too
    if original_ts != thread_ts:
        thread_context = await _fetch_thread_context_for_reply(
            client, channel, thread_ts, original_ts, limit=10
        )
        if thread_context:
            edit_msg = (
                f"**Thread Context:**\n\n{thread_context}\n\n---\n\n"
                f"**{edit_msg}**"
            )

    session_manager = get_session_manager()

    # Determine coding permission
    can_code = True
    if _team_auth and user_id:
        can_code = _team_auth.is_member(user_id)

    # Common kwargs for run_agent_session / _run_session_loop
    session_kwargs: dict[str, Any] = dict(
        flags=MessageFlags(),
        channel=channel,
        thread_ts=thread_ts,
        bot_user_id=bot_user_id,
        config=config,
        client=client,
        sdk_manager=_sdk_manager,
        mcp_server=_mcp_server,
        worktree_root=_worktree_manager.WORKTREE_ROOT if _worktree_manager else None,
        worktree_manager=_worktree_manager,
        is_proceed=False,
        repo_manager=repo_manager or _repo_manager,
        can_code=can_code,
        session_store=_session_store,
    )

    # ── State 1: Message still queued (not yet processed) ─────────────
    if await session_manager.update_queued(thread_ts, original_ts, clean_new):
        return  # Silent in-place update; agent hasn't seen it yet

    # ── State 2: Agent actively running ───────────────────────────────
    if await session_manager.is_active(thread_ts):
        task = session_manager._active_tasks.get(thread_ts)
        if task and not task.done():
            task.cancel()
        await session_manager.enqueue_priority(
            thread_ts,
            QueuedMessage(
                text=edit_msg, user_id=user_id, ts=original_ts, channel=channel
            ),
        )
        asyncio.create_task(
            _respawn_after_cancel(thread_ts, session_manager, **session_kwargs)
        )
        return

    # ── State 3: Already replied, SDK session still alive (≤ 1hr TTL) ─
    if _sdk_manager and _mcp_server and _sdk_manager.get_session(thread_ts):
        task = asyncio.create_task(
            run_agent_session(
                user_query=edit_msg, session_manager=session_manager, **session_kwargs
            )
        )
        session_manager.register_session(thread_ts, task)
        return

    # State 4: No session and outside window → already gated by 10-min check above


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
    user_id: str | None = None,
    team_id: str | None = None,
    files: list[dict] | None = None,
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

    # Check team authorization for coding features
    can_code = True
    if _team_auth and user_id:
        can_code = _team_auth.is_member(user_id)

    # Parse flags from the message
    flags = parse_message_flags(user_query)
    clean_query = flags.raw_query or user_query

    # Prepend file attachment annotations if present
    has_images = False
    if files:
        annotation = _format_file_annotations(files)
        if annotation:
            clean_query = f"{annotation}\n\n---\n\n{clean_query}"
            has_images = any(f["mimetype"] in _IMAGE_MIME_TYPES for f in files)
            if has_images and not flags.model:
                flags.model = "sonnet"

    # Reset vision model override when no images in this message
    if not has_images and not flags.model and _sdk_manager is not None:
        existing = _sdk_manager.get_session(thread_ts)
        if existing and existing.model_override:
            from strike.common.llm_settings import DEFAULT_VISION_MODEL
            if existing.model_override == DEFAULT_VISION_MODEL:
                log.info(
                    "No images in new message — clearing vision model override for %s",
                    thread_ts,
                )
                existing.model_override = None

    # Auto-upgrade @mentions containing Jam URLs to bug-fix workflow
    jam_match = _JAM_LINK_RE.search(clean_query)
    if jam_match and not clean_query.startswith("[BUG-FIX AUTOMATION]"):
        clean_query = _build_jam_bug_query(jam_match.group(0), clean_query)
        flags.model = "opus"

    # If this is a reply (not parent message), fetch thread context
    if ts != thread_ts:
        thread_context = await _fetch_thread_context_for_reply(
            client, channel, thread_ts, ts, limit=10
        )
        if thread_context:
            clean_query = (
                f"**Thread Context:**\n\n{thread_context}\n\n---\n\n"
                f"**Your task:** {clean_query}"
            )

    # Handle --plan mode restriction for non-engineers
    if flags.plan_mode and not can_code:
        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text=(
                "Plan mode is restricted to the engineering team. "
                "I'll run your query in read-only mode instead. "
                "Contact Galen to get added to @dept-engineering for full access."
            ),
        )
        flags.plan_mode = False

    # Handle --exit-plan: destroy old session, create fresh one with plan
    is_proceed = False
    if flags.exit_plan:
        session = _sdk_manager.get_session(thread_ts)
        if session is not None and session.plan_mode:
            plan_text = await _fetch_plan_by_walking_back(
                client, channel, thread_ts, bot_user_id
            )
            is_proceed = True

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
            flags.plan_mode = False  # Clear plan_mode only

    loop_task = asyncio.create_task(
        _run_session_loop(
            initial_query=clean_query,
            session_manager=session_manager,
            flags=flags,
            channel=channel,
            thread_ts=thread_ts,
            bot_user_id=bot_user_id,
            config=config,
            client=client,
            sdk_manager=_sdk_manager,
            mcp_server=_mcp_server,
            worktree_root=_worktree_manager.WORKTREE_ROOT
            if _worktree_manager
            else None,
            worktree_manager=_worktree_manager,
            is_proceed=is_proceed,
            repo_manager=repo_manager or _repo_manager,
            can_code=can_code,
            session_store=_session_store,
            recipient_team_id=team_id,
            recipient_user_id=user_id,
        )
    )
    session_manager.register_session(thread_ts, loop_task)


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
    """Handle reaction to interrupt an active session."""
    item = event.get("item", {})
    channel = item.get("channel", "")
    message_ts = item.get("ts", "")

    if not message_ts or not channel:
        return

    if _sdk_manager is None:
        return

    session_manager = get_session_manager()

    # Find the active task — first try the reacted message's ts directly
    task = session_manager._active_tasks.get(message_ts)

    # The reaction_added event doesn't include thread_ts, so we must
    # fetch the message to resolve which thread it belongs to.
    if task is None:
        try:
            result = await client.conversations_replies(
                channel=channel, ts=message_ts, limit=1
            )
            msgs = result.get("messages", [])
            if msgs:
                thread_ts = msgs[0].get("thread_ts", "")
                if thread_ts:
                    task = session_manager._active_tasks.get(thread_ts)
                    if task:
                        message_ts = thread_ts
        except Exception:
            log.debug("Failed to resolve thread_ts for reaction", exc_info=True)

    if task and not task.done():
        task.cancel()
    else:
        return

    # Clean up any pending questions
    registry = QuestionRegistry.get_instance()
    pq = registry.remove(message_ts)
    if pq is not None and not pq.event.is_set():
        pq.skipped = True
        pq.event.set()

    await client.chat_postMessage(
        channel=channel,
        thread_ts=message_ts,
        text="⏹️ Strike has been interrupted. You can continue the conversation by sending a new message.",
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
    global \
        _sdk_manager, \
        _mcp_server, \
        _config, \
        _worktree_manager, \
        _repo_manager, \
        _team_auth, \
        _session_store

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

    # Build the tool dispatcher (still used by MCP server internally)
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

    # Create the MCP server wrapping all tools
    _mcp_server = create_strike_mcp_server(
        dispatcher,
        worktree_manager=worktree_manager,
        git_ops=git_ops,
    )

    # Initialize persistent session store
    from pathlib import Path

    db_path = config.session_db_path or str(Path.home() / ".strike" / "sessions.db")
    _session_store = SessionStore(db_path)
    await _session_store.init()

    # Initialize SDK session manager
    _sdk_manager = SDKSessionManager(session_store=_session_store)
    _config = config
    _worktree_manager = worktree_manager
    _repo_manager = repo_manager

    # Initialize TeamAuth for coding feature authorization
    if config.allowed_coding_usergroup_id:
        from slack_sdk.web.async_client import AsyncWebClient

        team_client = AsyncWebClient(token=config.slack_bot_token)
        _team_auth = TeamAuth(
            client=team_client,
            usergroup_name=config.allowed_coding_usergroup_id,
        )
        await _team_auth.initialize()
        if _team_auth.is_configured:
            log.info(
                "TeamAuth enabled: %d members in @%s",
                _team_auth.member_count,
                config.allowed_coding_usergroup_id,
            )
        else:
            log.warning(
                "TeamAuth usergroup '%s' not found - coding features available to all",
                config.allowed_coding_usergroup_id,
            )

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
                if _session_store:
                    ttl_secs = config.session_ttl_days * 86400
                    await _session_store.cleanup(ttl_secs)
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
        files = _extract_file_metadata(event)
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
            user_id=event.get("user"),
            team_id=event.get("team"),
            files=files or None,
        )

    @app.event("message")
    async def handle_dm(event: dict[str, Any], say, client) -> None:
        # Handle DMs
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
                bot_user_id=bot_user_id,
                say=say,
                client=client,
                config=config,
                dispatcher=dispatcher,
                repo_manager=repo_manager,
                user_id=event.get("user"),
                team_id=event.get("team"),
                files=files or None,
            )
            return

        # Auto-detect Jam links in bug-report channel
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
                bot_user_id=bot_user_id,
                say=say,
                client=client,
                config=config,
                dispatcher=dispatcher,
                repo_manager=repo_manager,
                user_id=event.get("user"),
                team_id=event.get("team"),
            )

    @app.event("reaction_added")
    async def handle_reaction(event: dict[str, Any], client, **kwargs) -> None:
        reaction = event.get("reaction", "")
        log.info("[REACTION] Received reaction: %s", reaction)
        user = event.get("user", "unknown")

        # Skip if it's the bot's own reaction
        if user == bot_user_id:
            return

        if reaction in _INTERRUPT_EMOJIS:
            await _handle_cancel_reaction(event, client)

    @app.event({"type": "message", "subtype": "message_changed"})
    async def handle_message_changed(event: dict[str, Any], client) -> None:
        await _handle_edit(
            event,
            client,
            bot_user_id=bot_user_id,
            config=config,
            dispatcher=dispatcher,
            repo_manager=repo_manager,
        )

    # ── Plan mode button actions ─────────────────────────────────

    @app.action("plan_proceed")
    async def handle_plan_proceed(ack, body, client) -> None:
        await ack()
        if _sdk_manager is None or _mcp_server is None:
            return
        channel = body["channel"]["id"]
        thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]
        button_message_ts = body["message"]["ts"]
        user_id = body["user"]["id"]
        # Extract team_id from body if available
        team_id = body.get("team", {}).get("id") or body.get("user", {}).get("team_id")

        # Check if user is authorized to proceed with implementation
        can_code = True
        if _team_auth and user_id:
            can_code = _team_auth.is_member(user_id)

        if not can_code:
            await client.chat_postEphemeral(
                channel=channel,
                user=user_id,
                thread_ts=thread_ts,
                text=(
                    "Plan mode is restricted to the engineering team. "
                    "Contact Galen to get added to @dept-engineering for full access."
                ),
            )
            return

        # Update button message to show selected state
        try:
            await client.chat_update(
                channel=channel,
                ts=button_message_ts,
                text="Proceed selected",
                blocks=build_proceed_selected_blocks(),
            )
        except Exception:
            log.debug("Failed to update plan button message", exc_info=True)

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

        # 2. Destroy old session (clear context)
        await _sdk_manager.cancel(thread_ts)

        # 4. Create new session with plan as first message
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
                is_proceed=True,
                repo_manager=_repo_manager,
                can_code=can_code,
                session_store=_session_store,
                recipient_team_id=team_id,
                recipient_user_id=user_id,
            )
        )
        session_manager.register_session(thread_ts, task)

    @app.action("plan_feedback")
    async def handle_plan_feedback(ack, body, client) -> None:
        await ack()
        channel = body["channel"]["id"]
        thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]
        button_message_ts = body["message"]["ts"]

        # Open feedback modal first — trigger_id expires in 3s
        try:
            await client.views_open(
                trigger_id=body["trigger_id"],
                view=build_feedback_modal(thread_ts, button_message_ts),
            )
        except Exception as exc:
            log.warning("Failed to open feedback modal: %s", exc)
            try:
                await client.chat_postMessage(
                    channel=channel,
                    thread_ts=thread_ts,
                    text=":warning: Couldn't open the feedback form — please click *Give Feedback* again.",
                )
            except Exception:
                log.debug("Failed to send modal retry hint", exc_info=True)
            return

        # Update button message to show selection state
        try:
            await client.chat_update(
                channel=channel,
                ts=button_message_ts,
                text="Give Feedback selected",
                blocks=build_feedback_selected_blocks(),
            )
        except Exception:
            log.debug("Failed to update plan button message", exc_info=True)

    @app.action("plan_show")
    async def handle_plan_show(ack, body, client) -> None:
        await ack()
        if _sdk_manager is None or _mcp_server is None:
            return
        channel = body["channel"]["id"]
        thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]
        user_id = body["user"]["id"]

        # Check if user is authorized to view/update plans
        can_code = True
        if _team_auth and user_id:
            can_code = _team_auth.is_member(user_id)

        if not can_code:
            await client.chat_postEphemeral(
                channel=channel,
                user=user_id,
                thread_ts=thread_ts,
                text=(
                    "Plan mode is restricted to the engineering team. "
                    "Contact Galen to get added to @dept-engineering for full access."
                ),
            )
            return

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
                can_code=can_code,
                session_store=_session_store,
            )
        )
        session_manager.register_session(thread_ts, task)

    @app.action("plan_cancel")
    async def handle_plan_cancel(ack, body, client) -> None:
        await ack()
        channel = body["channel"]["id"]
        thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]
        button_message_ts = body["message"]["ts"]

        # Update button message to show cancelled state
        try:
            await client.chat_update(
                channel=channel,
                ts=button_message_ts,
                text="Cancelled",
                blocks=build_cancelled_blocks(),
            )
        except Exception:
            log.debug("Failed to update plan button message", exc_info=True)

        if _sdk_manager:
            await _sdk_manager.cancel(thread_ts)

        if _worktree_manager:
            try:
                await _worktree_manager.cleanup_task(thread_ts)
            except Exception:
                log.warning(
                    "Failed to cleanup worktrees for %s", thread_ts, exc_info=True
                )

    # ── Plan feedback modal submission ──────────────────────────

    @app.view("plan_feedback_modal")
    async def handle_plan_feedback_modal(ack, body, client) -> None:
        await ack()
        import json as _json

        view = body["view"]
        feedback_text = (
            view.get("state", {})
            .get("values", {})
            .get("feedback_block", {})
            .get("feedback_input", {})
            .get("value", "")
        )
        if not feedback_text:
            return

        metadata = _json.loads(view.get("private_metadata", "{}"))
        thread_ts = metadata.get("thread_ts", "")
        button_message_ts = metadata.get("button_message_ts", "")
        channel = body.get("user", {}).get("id", "")  # modal doesn't have channel

        if not thread_ts:
            return

        # We need the channel — find it from the button message context
        # Modal submissions don't include channel, so we look up the session
        if _sdk_manager is None or _mcp_server is None:
            return

        session = _sdk_manager.get_session(thread_ts)
        if session is None:
            return

        # Get channel from current_slack_context or the session
        from strike.common.context import current_slack_context

        slack_ctx = current_slack_context.get(None)
        if slack_ctx:
            channel = slack_ctx.channel
        else:
            # Fallback: walk the SDK manager for channel info
            # The session doesn't store channel, but we can try the session store
            if _session_store:
                try:
                    stored = await _session_store.get(thread_ts)
                    if stored:
                        channel = stored.get("channel", "")
                except Exception:
                    pass

        if not channel:
            log.warning("Could not determine channel for feedback modal")
            return

        # Update button message to show submitted feedback
        if button_message_ts:
            try:
                await client.chat_update(
                    channel=channel,
                    ts=button_message_ts,
                    text=f"Feedback: {feedback_text}",
                    blocks=build_feedback_submitted_blocks(feedback_text),
                )
            except Exception:
                log.debug(
                    "Failed to update button message with feedback", exc_info=True
                )

        # Route feedback to agent session
        user_id = body.get("user", {}).get("id", "")
        session_manager = get_session_manager()

        # Determine coding permission
        can_code = True
        if _team_auth and user_id:
            can_code = _team_auth.is_member(user_id)

        task = asyncio.create_task(
            run_agent_session(
                user_query=f"User feedback on the plan:\n\n{feedback_text}\n\nRevise the plan based on this feedback.",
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
                can_code=can_code,
                session_store=_session_store,
            )
        )
        session_manager.register_session(thread_ts, task)

    # ── Question action handlers ────────────────────────────────

    @app.action("question_open_modal")
    async def handle_question_open_modal(ack, body, client) -> None:
        await ack()
        thread_ts = body["actions"][0]["value"]

        registry = QuestionRegistry.get_instance()
        pq = registry.get(thread_ts)
        if pq is None:
            return

        metadata = {
            "thread_ts": pq.thread_ts,
            "channel": pq.channel,
            "message_ts": pq.message_ts,
        }
        modal = build_question_modal(pq.questions, metadata)

        try:
            await client.views_open(
                trigger_id=body["trigger_id"],
                view=modal,
            )
        except Exception as exc:
            log.warning("Failed to open question modal: %s", exc)
            # Expired trigger_id — nudge user to retry
            try:
                channel = body.get("channel", {}).get("id") or pq.channel
                await client.chat_postMessage(
                    channel=channel,
                    thread_ts=thread_ts,
                    text=":warning: Couldn't open the form — please click *Answer Questions* again.",
                )
            except Exception:
                log.debug("Failed to send modal retry hint", exc_info=True)

    @app.view("question_submit_modal")
    async def handle_question_submit_modal(ack, body, client, view) -> None:
        await ack()
        import json as _json

        meta = _json.loads(view["private_metadata"])
        thread_ts = meta["thread_ts"]
        channel = meta["channel"]
        message_ts = meta["message_ts"]

        registry = QuestionRegistry.get_instance()
        pq = registry.get(thread_ts)
        if pq is None:
            return

        state_values = view.get("state", {}).get("values", {})
        answers: dict[str, Any] = {}

        for idx in range(len(pq.questions)):
            block_id = f"question_block_{idx}"
            action_id = f"question_select_{idx}"
            other_block_id = f"question_other_block_{idx}"
            other_action_id = f"question_other_input_{idx}"

            block_state = state_values.get(block_id, {}).get(action_id, {})

            # Check for radio_buttons (single select)
            selected = block_state.get("selected_option")
            if selected:
                value = selected.get("value", "")
                if value == "__other__":
                    other_state = state_values.get(other_block_id, {}).get(
                        other_action_id, {}
                    )
                    value = other_state.get("value", "Other")
                answers[str(idx)] = value
                continue

            # Check for checkboxes (multi select)
            selected_options = block_state.get("selected_options", [])
            if selected_options:
                values = []
                has_other = False
                for opt in selected_options:
                    v = opt.get("value", "")
                    if v == "__other__":
                        has_other = True
                    else:
                        values.append(v)
                if has_other:
                    other_state = state_values.get(other_block_id, {}).get(
                        other_action_id, {}
                    )
                    other_text = other_state.get("value", "Other")
                    values.append(other_text)
                answers[str(idx)] = values
                continue

            # No radio/checkbox selected — check for custom text input
            other_state = state_values.get(other_block_id, {}).get(
                other_action_id, {}
            )
            custom_text = other_state.get("value")
            if custom_text:
                answers[str(idx)] = custom_text
            else:
                answers[str(idx)] = None

        pq.answers = answers

        answered_blocks = build_answered_blocks(pq.questions, answers)
        try:
            await client.chat_update(
                channel=channel,
                ts=message_ts,
                text="Questions answered.",
                blocks=answered_blocks,
            )
        except Exception:
            log.debug("Failed to update question message", exc_info=True)

        pq.event.set()

    @app.view_closed("question_submit_modal")
    async def handle_question_skip_modal(ack, body, client, view) -> None:
        await ack()
        import json as _json

        meta = _json.loads(view["private_metadata"])
        thread_ts = meta["thread_ts"]
        channel = meta["channel"]
        message_ts = meta["message_ts"]

        registry = QuestionRegistry.get_instance()
        pq = registry.get(thread_ts)
        if pq is None:
            return

        pq.skipped = True

        answered_blocks = build_answered_blocks(pq.questions, {}, skipped=True)
        try:
            await client.chat_update(
                channel=channel,
                ts=message_ts,
                text="Questions skipped.",
                blocks=answered_blocks,
            )
        except Exception:
            log.debug("Failed to update skipped question message", exc_info=True)

        pq.event.set()

    handler = AsyncSocketModeHandler(app, config.slack_app_token)
    await handler.start_async()
