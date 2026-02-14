"""Response delivery — chunking, splitting, and posting to Slack."""

from __future__ import annotations

import re
from typing import Any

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


async def deliver_response(
    client,
    channel: str,
    thread_ts: str,
    answer: str,
    extra_blocks: list[dict] | None = None,
) -> None:
    """Pick the right delivery tier and send the response.

    If *extra_blocks* is provided (e.g. plan-mode buttons), they are appended
    to the last posted message as Block Kit blocks.
    """
    length = len(answer)

    if length <= _SHORT_LIMIT:
        kwargs: dict[str, Any] = dict(
            channel=channel, thread_ts=thread_ts, text=answer,
        )
        if extra_blocks:
            kwargs["blocks"] = [
                {"type": "section", "text": {"type": "mrkdwn", "text": answer}},
                *extra_blocks,
            ]
        await client.chat_postMessage(**kwargs)

    elif length <= _MEDIUM_LIMIT:
        chunks = _split_at_points(answer, _SLACK_CHAR_LIMIT)
        for i, chunk in enumerate(chunks):
            kwargs = dict(channel=channel, thread_ts=thread_ts, text=chunk)
            if extra_blocks and i == len(chunks) - 1:
                kwargs["blocks"] = [
                    {"type": "section", "text": {"type": "mrkdwn", "text": chunk}},
                    *extra_blocks,
                ]
            await client.chat_postMessage(**kwargs)

    else:
        summary = _extract_summary(answer)
        kwargs = dict(channel=channel, thread_ts=thread_ts, text=summary)
        if extra_blocks:
            kwargs["blocks"] = [
                {"type": "section", "text": {"type": "mrkdwn", "text": summary}},
                *extra_blocks,
            ]
        await client.chat_postMessage(**kwargs)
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
