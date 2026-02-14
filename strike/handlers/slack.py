"""Slack event handlers + threading."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict
from typing import Any

from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp

from strike.agents.slack import run_slack_agent
from strike.common.cost import CostTracker
from strike.common.models import QueuedMessage
from strike.common.session import get_session_manager
from strike.tools import ToolDispatcher
from strike.common.config import Settings

log = logging.getLogger("strike.slack")

_PROCESSED_EVENTS: OrderedDict[str, float] = OrderedDict()
_TTL_SECONDS = 300

_HOURGLASS_REACTION = "hourglass_flowing_sand"
_AGENT_MAX_RETRIES = 3
_AGENT_BACKOFF_BASE = 2.0


def _is_already_processed(event_ts: str) -> bool:
    now = time.time()

    expired = [ts for ts, t in _PROCESSED_EVENTS.items() if now - t > _TTL_SECONDS]
    for ts in expired:
        del _PROCESSED_EVENTS[ts]

    if event_ts in _PROCESSED_EVENTS:
        return True

    _PROCESSED_EVENTS[event_ts] = now
    return False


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


def _format_tool_status(tool_name: str, tool_input: dict) -> str:
    """Build a human-readable status string from tool name + input."""
    match tool_name:
        case "search_code":
            pattern = tool_input.get("pattern", "")
            repo = tool_input.get("repo")
            if repo:
                return f"Searching for '{pattern}' in {repo}..."
            return f"Searching for '{pattern}' across repos..."
        case "read_file":
            repo = tool_input.get("repo", "")
            path = tool_input.get("path", "")
            return f"Reading {repo}/{path}..."
        case "list_files":
            repo = tool_input.get("repo", "")
            path = tool_input.get("path", "")
            if path:
                return f"Browsing {repo}/{path}..."
            return f"Browsing {repo} files..."
        case "search_confluence":
            query = tool_input.get("query", "")
            return f"Searching docs for '{query}'..."
        case "read_confluence_page":
            return "Reading a doc page..."
        case "list_confluence_images":
            return "Looking at page images..."
        case "fetch_confluence_image":
            return "Analyzing an image..."
        case "browse_figma_files":
            return "Browsing Figma files..."
        case "read_figma_file":
            return "Reading a design file..."
        case "memory_search":
            return "Checking memory..."
        case "memory_store":
            return "Saving to memory..."
        case "list_pull_requests":
            repo = tool_input.get("repo", "")
            return f"Checking PRs in {repo}..."
        case "get_pull_request":
            repo = tool_input.get("repo", "")
            pr = tool_input.get("pr_number", "")
            return f"Reading PR #{pr} in {repo}..."
        case "get_pr_diff":
            repo = tool_input.get("repo", "")
            pr = tool_input.get("pr_number", "")
            return f"Reviewing changes in PR #{pr}..."
        case "read_pr_file":
            path = tool_input.get("path", "")
            pr = tool_input.get("pr_number", "")
            return f"Reading {path} from PR #{pr}..."
        case _:
            return "is working..."


async def _set_status(client, channel: str, thread_ts: str, status: str) -> None:
    """Set the assistant typing status in a thread.

    Silently catches errors for contexts where the API isn't supported.
    """
    try:
        await client.assistant_threads_setStatus(
            channel_id=channel,
            thread_ts=thread_ts,
            status=status,
        )
    except Exception:
        log.debug("assistant.threads.setStatus not supported in this context")


def _should_handle_dm(event: dict[str, Any], bot_user_id: str) -> bool:
    """Return True if this message event is a DM *without* a mention.

    DMs that contain @bot are already handled by the app_mention handler,
    so we skip them here to avoid processing the same message twice.
    """
    if event.get("channel_type", "") not in ("im", "mpim"):
        return False
    if event.get("bot_id") or event.get("subtype"):
        return False
    if f"<@{bot_user_id}>" in event.get("text", ""):
        return False
    return True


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
    """Shared logic for handling a user query from any Slack surface."""
    if not user_query:
        await say(
            text="Hey! Ask me a question and I'll search code, docs, and designs for you.",
            thread_ts=thread_ts,
        )
        return

    session_manager = get_session_manager()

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

    task = asyncio.create_task(
        _run_agent_session(
            user_query=user_query,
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
            channel=channel,
            timestamp=ts,
            name=_HOURGLASS_REACTION,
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


async def _run_agent_session(
    *,
    user_query: str,
    channel: str,
    thread_ts: str,
    bot_user_id: str | None,
    config: Settings,
    dispatcher: ToolDispatcher,
    client,
    session_manager,
) -> None:
    for attempt in range(_AGENT_MAX_RETRIES + 1):
        try:
            checkpoint = await session_manager.load_checkpoint(thread_ts)

            if checkpoint:
                messages = checkpoint.messages
                start_round = checkpoint.round_num
                thread_context = checkpoint.thread_context
            else:
                messages = None
                start_round = 1
                thread_context = None
                if thread_ts != thread_ts:
                    thread_context = await _build_thread_context(
                        client, channel, thread_ts, bot_user_id=bot_user_id
                    )

            await _set_status(client, channel, thread_ts, "is thinking...")

            async def on_tool_call(tool_calls: list[tuple[str, dict]]) -> None:
                name, inp = tool_calls[0]
                status = _format_tool_status(name, inp)
                await _set_status(client, channel, thread_ts, status)

            tracker = CostTracker("slack_agent")
            answer = await run_slack_agent(
                query=user_query,
                config=config,
                dispatcher=dispatcher,
                thread_context=thread_context,
                on_tool_call=on_tool_call,
                cost_tracker=tracker,
                session_manager=session_manager,
                thread_ts=thread_ts,
                client=client,
                channel=channel,
                initial_messages=messages,
                start_round=start_round,
            )
            tracker.log_summary()

            await session_manager.clear_checkpoint(thread_ts)
            await _deliver_response(client, channel, thread_ts, answer)
            return

        except Exception:
            log.exception(
                "Agent failed for query: %s (attempt %d)", user_query, attempt
            )

            if attempt == _AGENT_MAX_RETRIES:
                await session_manager.clear_checkpoint(thread_ts)
                await _set_status(client, channel, thread_ts, "")
                await client.chat_postMessage(
                    channel=channel,
                    thread_ts=thread_ts,
                    text=":warning: Sorry, I hit an error while searching. Please try again.",
                )
                return

            delay = _AGENT_BACKOFF_BASE**attempt
            await asyncio.sleep(delay)

        finally:
            await session_manager.unregister_session(thread_ts)


async def start_slack(
    config: Settings,
    *,
    repo_manager,
    memory,
    confluence_client=None,
    figma_client=None,
    github_client=None,
) -> None:
    """Boot the Slack app and start listening via Socket Mode."""
    app = AsyncApp(token=config.slack_bot_token)

    auth_response = await app.client.auth_test()
    bot_user_id: str = auth_response["user_id"]

    dispatcher = ToolDispatcher(
        repo_manager=repo_manager,
        confluence_client=confluence_client,
        figma_client=figma_client,
        memory=memory,
        github_client=github_client,
    )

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

    handler = AsyncSocketModeHandler(app, config.slack_app_token)
    await handler.start_async()


async def _deliver_response(client, channel: str, thread_ts: str, answer: str) -> None:
    """Pick the right delivery tier and send the response.

    Slack counts characters with len(text). Hard cap is 40,000 chars.
    The first chat_postMessage auto-clears the assistant spinner status.
    """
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
    """Split *text* into chunks of at most *max_len* characters.

    Splits at logical boundaries in priority order:
      1. Markdown headings / bullet points / numbered items
      2. Paragraph breaks (blank lines)
      3. Sentence endings (". ")
      4. Word boundaries (spaces)
    """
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
    """Find the best position to split *text* within *max_len* chars."""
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
    """Pull the first few meaningful lines as a summary for the file-upload tier."""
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


async def _build_thread_context(
    client, channel: str, thread_ts: str, bot_user_id: str | None
) -> list[dict[str, str]]:
    """Fetch thread history and build conversation context for the agent."""
    result = await client.conversations_replies(channel=channel, ts=thread_ts, limit=50)
    messages = result.get("messages", [])

    context = []
    for msg in messages[:-1]:
        text = _MENTION_RE.sub("", msg.get("text", "")).strip()
        if not text:
            continue

        if msg.get("bot_id") or (bot_user_id and msg.get("user") == bot_user_id):
            context.append({"role": "assistant", "content": text})
        else:
            context.append({"role": "user", "content": text})

    return context
