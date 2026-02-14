"""Slack event handlers — routes messages to Claude Agent SDK sessions."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions
from claude_agent_sdk.types import AssistantMessage, TextBlock
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp

from strike.agents.definitions import ALL_SUB_AGENTS
from strike.agents.sdk_hooks import build_hooks
from strike.agents.sdk_session import SDKSessionManager
from strike.common.config import Settings
from strike.common.flags import MessageFlags, parse_message_flags
from strike.common.models import QueuedMessage
from strike.common.session import get_session_manager
from strike.prompts.builder import build_system_prompt
from strike.services.git_ops import GitOpsService
from strike.services.worktree import WorktreeManager
from strike.tools.mcp_server import create_strike_mcp_server
from strike.tools.dispatcher import ToolDispatcher

log = logging.getLogger("strike.slack")

# ── Constants ────────────────────────────────────────────────────────

_PROCESSED_EVENTS: OrderedDict[str, float] = OrderedDict()
_TTL_SECONDS = 300

_HOURGLASS_REACTION = "hourglass_flowing_sand"
_AGENT_MAX_RETRIES = 3
_AGENT_BACKOFF_BASE = 2.0

_MENTION_RE = re.compile(r"<@[A-Z0-9]+>\s*")

_SHORT_LIMIT = 4_000
_MEDIUM_LIMIT = 30_000
_SLACK_CHAR_LIMIT = 40_000

_POINT_RE = re.compile(
    r"\n(?="
    r"#{1,6}\s"
    r"|\d+[\.\)]\s"
    r"|[-*+]\s"
    r"|\n"
    r")"
)

# Model alias → full model ID mapping
_MODEL_ALIASES: dict[str, str] = {
    "opus": "claude-opus-4-6",
    "sonnet": "claude-sonnet-4-5-20250929",
    "haiku": "claude-haiku-4-5-20251001",
}

# ── Module-level state (initialized via start_slack) ─────────────────

_sdk_manager: SDKSessionManager | None = None
_mcp_server: Any = None
_config: Settings | None = None
_worktree_manager: WorktreeManager | None = None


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


# ── Slack status helper ──────────────────────────────────────────────


async def _set_status(client, channel: str, thread_ts: str, status: str) -> None:
    """Set the assistant typing status in a thread."""
    try:
        await client.assistant_threads_setStatus(
            channel_id=channel,
            thread_ts=thread_ts,
            status=status,
        )
    except Exception:
        log.debug("assistant.threads.setStatus not supported in this context")


# ── DM filter ────────────────────────────────────────────────────────


def _should_handle_dm(event: dict[str, Any], bot_user_id: str) -> bool:
    """Return True if this message event is a DM without a mention."""
    if event.get("channel_type", "") not in ("im", "mpim"):
        return False
    if event.get("bot_id") or event.get("subtype"):
        return False
    if f"<@{bot_user_id}>" in event.get("text", ""):
        return False
    return True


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

    # Parse flags from the message
    flags = parse_message_flags(user_query)
    clean_query = flags.raw_query or user_query

    task = asyncio.create_task(
        _run_agent_session(
            user_query=clean_query,
            flags=flags,
            channel=channel,
            thread_ts=thread_ts,
            bot_user_id=bot_user_id,
            config=config,
            dispatcher=dispatcher,
            client=client,
            session_manager=session_manager,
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


# ── Agent session (SDK-based) ────────────────────────────────────────


def _resolve_model(flags: MessageFlags, config: Settings) -> str:
    """Resolve the model to use based on flags and config."""
    if flags.model:
        return _MODEL_ALIASES.get(flags.model, config.claude_model)
    return config.claude_model


def _build_options(
    flags: MessageFlags,
    config: Settings,
    channel: str,
    thread_ts: str,
    client,
) -> ClaudeAgentOptions:
    """Build ClaudeAgentOptions for a new SDK session."""
    model = _resolve_model(flags, config)
    system_prompt = build_system_prompt(config, plan_mode=flags.plan_mode)

    # Build hooks with Slack status callback
    async def set_status(status: str) -> None:
        await _set_status(client, channel, thread_ts, status)

    hooks = build_hooks(set_status=set_status)

    return ClaudeAgentOptions(
        mcp_servers={"strike": _mcp_server},
        allowed_tools=[
            "mcp__strike__*",
            "Read", "Write", "Edit", "Bash", "Glob", "Grep", "Task",
        ],
        permission_mode="bypassPermissions",
        model=model,
        system_prompt=system_prompt,
        hooks=hooks,
        agents=ALL_SUB_AGENTS,
    )


async def _run_agent_session(
    *,
    user_query: str,
    flags: MessageFlags,
    channel: str,
    thread_ts: str,
    bot_user_id: str | None,
    config: Settings,
    dispatcher: ToolDispatcher,
    client,
    session_manager,
) -> None:
    """Run a query through the Claude Agent SDK session."""
    for attempt in range(_AGENT_MAX_RETRIES + 1):
        try:
            await _set_status(client, channel, thread_ts, "is thinking...")

            # Get or create an SDK session for this thread
            def options_factory():
                return _build_options(flags, config, channel, thread_ts, client)

            session = await _sdk_manager.get_or_create(
                thread_ts, flags, options_factory
            )

            # Send the query and collect the response
            response_parts: list[str] = []
            await session.client.query(user_query)
            async for msg in session.client.receive_response():
                if isinstance(msg, AssistantMessage):
                    for block in msg.content:
                        if isinstance(block, TextBlock):
                            response_parts.append(block.text)

            answer = "\n".join(response_parts) if response_parts else ""

            if not answer:
                answer = "I processed your request but didn't generate a text response. The action may have been completed through tool calls."

            await _deliver_response(client, channel, thread_ts, answer)
            return

        except Exception:
            log.exception(
                "Agent failed for query: %s (attempt %d)", user_query, attempt
            )

            if attempt == _AGENT_MAX_RETRIES:
                await _set_status(client, channel, thread_ts, "")
                await client.chat_postMessage(
                    channel=channel,
                    thread_ts=thread_ts,
                    text=":warning: Sorry, I hit an error while processing your request. Please try again.",
                )
                return

            delay = _AGENT_BACKOFF_BASE**attempt
            await asyncio.sleep(delay)

        finally:
            await session_manager.unregister_session(thread_ts)


# ── Cancel via emoji reaction ────────────────────────────────────────


async def _handle_cancel_reaction(event: dict[str, Any], client) -> None:
    """Handle ❌ reaction to cancel an active session."""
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

    log.info("Cancel requested via ❌ reaction for thread %s", thread_ts)
    await _sdk_manager.cancel(thread_ts)

    # Also clean up any worktrees for this task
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
) -> None:
    """Boot the Slack app and start listening via Socket Mode."""
    global _sdk_manager, _mcp_server, _config, _worktree_manager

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

    # Start background cleanup task for idle sessions
    async def _cleanup_loop():
        while True:
            await asyncio.sleep(300)  # every 5 minutes
            try:
                await _sdk_manager.cleanup_idle(ttl_seconds=3600)
                if _worktree_manager:
                    await _worktree_manager.cleanup_stale(ttl_seconds=3600)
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
        )

    @app.event("message")
    async def handle_dm(event: dict[str, Any], say, client) -> None:
        if _is_already_processed(event.get("ts", "")):
            return
        if not _should_handle_dm(event, bot_user_id):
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
        )

    @app.event("reaction_added")
    async def handle_reaction(event: dict[str, Any], client, **kwargs) -> None:
        if event.get("reaction") == "x":
            await _handle_cancel_reaction(event, client)

    handler = AsyncSocketModeHandler(app, config.slack_app_token)
    await handler.start_async()


# ── Response delivery (unchanged from original) ──────────────────────


async def _deliver_response(client, channel: str, thread_ts: str, answer: str) -> None:
    """Pick the right delivery tier and send the response."""
    length = len(answer)

    if length <= _SHORT_LIMIT:
        await client.chat_postMessage(channel=channel, thread_ts=thread_ts, text=answer)

    elif length <= _MEDIUM_LIMIT:
        chunks = _split_at_points(answer, _SLACK_CHAR_LIMIT)
        for chunk in chunks:
            await client.chat_postMessage(
                channel=channel, thread_ts=thread_ts, text=chunk
            )

    else:
        summary = _extract_summary(answer)
        await client.chat_postMessage(
            channel=channel, thread_ts=thread_ts, text=summary
        )
        await client.files_upload_v2(
            channel=channel,
            thread_ts=thread_ts,
            content=answer,
            filename="response.md",
            title="Full response",
            initial_comment=":page_facing_up: Full response attached below.",
        )


def _split_at_points(text: str, max_len: int) -> list[str]:
    """Split text into chunks at logical boundaries."""
    if len(text) <= max_len:
        return [text]

    chunks: list[str] = []
    while text:
        if len(text) <= max_len:
            chunks.append(text)
            break
        split_at = _find_split_point(text, max_len)
        chunks.append(text[:split_at].rstrip())
        text = text[split_at:].lstrip("\n")

    return chunks


def _find_split_point(text: str, max_len: int) -> int:
    """Find the best position to split text within max_len chars."""
    window = text[:max_len]

    best = -1
    for m in _POINT_RE.finditer(window):
        best = m.start()
    if best > 0:
        return best

    pos = window.rfind("\n\n")
    if pos > 0:
        return pos

    pos = max(window.rfind(". "), window.rfind(".\n"))
    if pos > 0:
        return pos + 1

    pos = window.rfind(" ")
    if pos > 0:
        return pos

    return max_len


def _extract_summary(text: str, max_lines: int = 8) -> str:
    """Pull the first few meaningful lines as a summary."""
    lines = text.split("\n")
    summary_lines: list[str] = []
    for line in lines:
        if len(summary_lines) >= max_lines:
            break
        stripped = line.strip()
        if stripped:
            summary_lines.append(line)

    summary = "\n".join(summary_lines)
    if len(text) > len(summary):
        summary += "\n\n:point_down: _See the full response in the attached file._"
    return summary


