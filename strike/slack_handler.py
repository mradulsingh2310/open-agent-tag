"""Slack event handlers + threading."""

from __future__ import annotations

import logging
import re
from typing import Any

from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp

from strike.agent import run_agent
from strike.tools import ToolDispatcher
from strike.utils.config import Settings

log = logging.getLogger("strike.slack")

# Regex to strip <@BOT_ID> mentions from the message text
_MENTION_RE = re.compile(r"<@[A-Z0-9]+>\s*")

# ── Slack character limits ─────────────────────────────────────────────
# Slack counts characters via len(text), hard cap is 40,000.
# Slack recommends ≤4,000 chars for best rendering.
#
# Delivery tiers (based on character count):
_SHORT_LIMIT = 4_000   # Single message — within Slack's recommended limit
_MEDIUM_LIMIT = 30_000  # Split into thread replies
# Above _MEDIUM_LIMIT → upload as file
_SLACK_CHAR_LIMIT = 40_000  # Slack's hard cap per message

# Patterns that mark the start of a logical "point" or section.
# Order matters: we prefer splitting at headings > bullet/numbered items > paragraphs > sentences.
_POINT_RE = re.compile(
    r"\n(?="
    r"#{1,6}\s"       # markdown headings
    r"|\d+[\.\)]\s"   # numbered list items: "1. " or "1) "
    r"|[-*+]\s"       # bullet list items
    r"|\n"            # paragraph break (blank line)
    r")"
)


def _should_handle_dm(event: dict[str, Any], bot_user_id: str) -> bool:
    """Return True if this message event is a DM *without* a mention.

    DMs that contain @bot are already handled by the app_mention handler,
    so we skip them here to avoid processing the same message twice.
    """
    if event.get("channel_type", "") not in ("im", "mpim"):
        return False
    if event.get("bot_id") or event.get("subtype"):
        return False
    # Skip messages with @mention — app_mention handler covers those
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

    # Post a "Searching..." placeholder
    searching_msg = await client.chat_postMessage(
        channel=channel,
        thread_ts=thread_ts,
        text=":mag: Searching...",
    )
    searching_ts = searching_msg["ts"]

    try:
        # Build thread context for follow-ups
        thread_context = None
        if thread_ts != ts:
            thread_context = await _build_thread_context(
                client, channel, thread_ts, bot_user_id=bot_user_id
            )

        answer = await run_agent(
            query=user_query,
            config=config,
            dispatcher=dispatcher,
            thread_context=thread_context,
        )

        await _deliver_response(
            client, channel, thread_ts, searching_ts, answer
        )

    except Exception:
        log.exception("Agent failed for query: %s", user_query)
        await client.chat_update(
            channel=channel,
            ts=searching_ts,
            text=":warning: Sorry, I hit an error while searching. Please try again.",
        )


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

    # Resolve the bot's own user ID so we can detect mentions in DMs
    auth_response = await app.client.auth_test()
    bot_user_id: str = auth_response["user_id"]

    dispatcher = ToolDispatcher(
        repo_manager=repo_manager,
        confluence_client=confluence_client,
        figma_client=figma_client,
        memory=memory,
        github_client=github_client,
    )

    # Register app_mention BEFORE message so it takes priority
    @app.event("app_mention")
    async def handle_mention(event: dict[str, Any], say, client) -> None:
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


# ── Delivery logic ─────────────────────────────────────────────────────

async def _deliver_response(
    client, channel: str, thread_ts: str, placeholder_ts: str, answer: str
) -> None:
    """Pick the right delivery tier and send the response.

    Slack counts characters with len(text). Hard cap is 40,000 chars.
    """
    length = len(answer)

    if length <= _SHORT_LIMIT:
        # Tier 1 — single message (≤4k chars, within Slack's recommended limit)
        await _safe_chat_update(client, channel, thread_ts, placeholder_ts, answer)

    elif length <= _MEDIUM_LIMIT:
        # Tier 2 — split into thread replies at logical boundaries
        chunks = _split_at_points(answer, _SLACK_CHAR_LIMIT)
        await _safe_chat_update(client, channel, thread_ts, placeholder_ts, chunks[0])
        for chunk in chunks[1:]:
            await client.chat_postMessage(
                channel=channel, thread_ts=thread_ts, text=chunk
            )

    else:
        # Tier 3 — upload full response as a file
        summary = _extract_summary(answer)
        await _safe_chat_update(client, channel, thread_ts, placeholder_ts, summary)
        await client.files_upload_v2(
            channel=channel,
            thread_ts=thread_ts,
            content=answer,
            filename="response.md",
            title="Full response",
            initial_comment=":page_facing_up: Full response attached below.",
        )


async def _safe_chat_update(
    client, channel: str, thread_ts: str, msg_ts: str, text: str
) -> None:
    """Update a message, falling back to file upload if Slack still rejects it."""
    try:
        await client.chat_update(channel=channel, ts=msg_ts, text=text)
    except Exception as exc:
        if "msg_too_long" in str(exc):
            log.warning("msg_too_long on chat_update (%d chars), falling back to file upload", len(text))
            truncated = _extract_summary(text)
            await client.chat_update(channel=channel, ts=msg_ts, text=truncated)
            await client.files_upload_v2(
                channel=channel,
                thread_ts=thread_ts,
                content=text,
                filename="response.md",
                title="Full response",
            )
        else:
            raise


# ── Splitting helpers ──────────────────────────────────────────────────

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

    # 1. Try splitting at the last point/section boundary.
    #    _POINT_RE matches \n followed by a heading, bullet, number, or blank line.
    best = -1
    for m in _POINT_RE.finditer(window):
        best = m.start()
    if best > 0:
        return best

    # 2. Last paragraph break (double newline).
    pos = window.rfind("\n\n")
    if pos > 0:
        return pos

    # 3. Last sentence ending.
    #    Look for ". " or ".\n" — avoids splitting inside "e.g." by preferring late matches.
    pos = max(window.rfind(". "), window.rfind(".\n"))
    if pos > 0:
        return pos + 1  # include the period in the first chunk

    # 4. Last word boundary.
    pos = window.rfind(" ")
    if pos > 0:
        return pos

    # 5. Hard cut (shouldn't happen with normal text).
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


# ── Thread context ─────────────────────────────────────────────────────

async def _build_thread_context(
    client, channel: str, thread_ts: str, bot_user_id: str | None
) -> list[dict[str, str]]:
    """Fetch thread history and build conversation context for the agent."""
    result = await client.conversations_replies(
        channel=channel, ts=thread_ts, limit=50
    )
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
