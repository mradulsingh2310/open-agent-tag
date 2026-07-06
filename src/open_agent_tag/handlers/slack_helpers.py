"""Pure utility functions extracted from slack.py.

These have no dependencies on module-level state or the Slack app object.
"""

from __future__ import annotations

import logging
import re
import time
from collections import OrderedDict
from typing import Any

log = logging.getLogger("open_agent_tag.slack")

# ── Constants ────────────────────────────────────────────────────────

_PROCESSED_EVENTS: OrderedDict[str, float] = OrderedDict()
_TTL_SECONDS = 300

_HOURGLASS_REACTION = "hourglass_flowing_sand"
_MENTION_RE = re.compile(r"<@[A-Z0-9]+>\s*")
_JAM_LINK_RE = re.compile(r"https?://jam\.dev/s/[\w-]+")

# Emojis that trigger session interrupt (cross/cancel variants)
_INTERRUPT_EMOJIS = {"x", "heavy_multiplication_x", "cross_mark", "❌"}

_IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
_MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB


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
    """Return True if this DM should be handled by the message handler."""
    if event.get("channel_type", "") not in ("im", "mpim"):
        return False
    subtype = event.get("subtype")
    if event.get("bot_id") or (subtype and subtype != "file_share"):
        return False
    return True


# ── Jam.dev bug-report helpers ──────────────────────────────────────


def _should_handle_jam_bug(event: dict[str, Any], config) -> bool:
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


# ── File attachment helpers ──────────────────────────────────────────


def _extract_file_metadata(event: dict[str, Any]) -> list[dict]:
    """Pull file metadata from a Slack event's ``files`` array."""
    raw_files = event.get("files", [])
    files = []
    for f in raw_files:
        files.append(
            {
                "id": f.get("id", ""),
                "name": f.get("name", "unknown"),
                "mimetype": f.get("mimetype", ""),
                "size": f.get("size", 0),
                "filetype": f.get("filetype", ""),
            }
        )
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
        lines.append(
            "Use `fetch_slack_image` to view images. Use `fetch_slack_file` to download files to the worktree."
        )
    else:
        lines.append("Use `fetch_slack_file` to download files to the worktree.")

    return "\n".join(lines)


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
        if text == "Do you want to implement this plan?":
            continue
        if text:
            return text
    return None


async def _fetch_thread_context_for_reply(
    client, channel: str, thread_ts: str, current_ts: str, limit: int = 10
) -> str | None:
    """Fetch thread messages before the current message to provide context."""
    try:
        result = await client.conversations_replies(
            channel=channel,
            ts=thread_ts,
            limit=100,
        )
        messages = result.get("messages", [])

        current_idx = None
        for i, msg in enumerate(messages):
            if msg.get("ts") == current_ts:
                current_idx = i
                break

        if current_idx is None or current_idx == 0:
            return None

        context_messages = messages[:current_idx]
        if len(context_messages) > limit:
            context_messages = context_messages[-limit:]

        formatted = []
        for msg in context_messages:
            text = msg.get("text", "").strip()
            if not text:
                continue
            if text == "Do you want to implement this plan?":
                continue
            if text.startswith(":mag: Bug detected"):
                continue

            user_id = msg.get("user") or "unknown"
            user_display = f"<@{user_id}>" if user_id != "unknown" else "unknown"
            entry = f"{user_display}: {text}"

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
