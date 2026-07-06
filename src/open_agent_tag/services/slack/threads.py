"""Slack thread reader mixin — read and summarize threads."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING

import anthropic
from slack_sdk.errors import SlackApiError

from open_agent_tag.common.retry import RateLimitError, retry

if TYPE_CHECKING:
    from slack_sdk.web.async_client import AsyncWebClient

    from open_agent_tag.services.slack.config import SlackContextSettings

log = logging.getLogger("open_agent_tag.slack_context.threads")


class SlackThreadsMixin:
    """Mixin providing thread reading and context-aware summarization."""

    _bot_client: AsyncWebClient
    _settings: SlackContextSettings
    _anthropic_api_key: str

    async def _resolve_user(self, user_id: str) -> str: ...
    async def _resolve_mentions(self, text: str) -> str: ...

    @retry()
    async def read_thread(
        self,
        channel: str,
        thread_ts: str,
        user_query: str | None = None,
    ) -> str:
        """Read a Slack thread. Summarizes with Haiku if >10 messages.

        Args:
            channel: Channel ID containing the thread.
            thread_ts: Thread parent timestamp.
            user_query: The user's original question (focuses the summary).
        """
        try:
            resp = await self._bot_client.conversations_replies(
                channel=channel,
                ts=thread_ts,
                limit=self._settings.max_thread_messages,
            )
        except SlackApiError as e:
            if e.response.status_code == 429:
                retry_after = float(e.response.headers.get("Retry-After", 5))
                raise RateLimitError("Slack thread 429", retry_after=retry_after)
            error = e.response["error"]
            if error == "channel_not_found":
                return (
                    f"Cannot read thread: channel {channel} not found. "
                    "The bot may not be invited to this channel."
                )
            if error == "thread_not_found":
                return f"Thread not found in channel {channel}."
            return f"Failed to read thread: {error}"

        messages = resp.get("messages", [])
        if not messages:
            return "Thread is empty."

        # Format all messages (skip file-only uploads)
        formatted = []
        image_files = []
        for msg in messages:
            fmt = await self._format_thread_message(msg)
            if fmt is not None:
                formatted.append(fmt)
            image_files.extend(_extract_image_files(msg))

        # If <= 10 messages, return verbatim
        if len(messages) <= 10:
            result = f"Thread ({len(messages)} messages):\n\n" + "\n\n".join(formatted)
        else:
            # Summarize with Haiku
            result = await self._summarize_thread(formatted, user_query, len(messages))

        # Append image indicators
        if image_files:
            img_lines = "\n".join(f"[Image: {f['name']} (file_id: {f['id']})]" for f in image_files)
            result += f"\n\nImages in thread:\n{img_lines}"

        return result

    async def _format_thread_message(self, msg: dict) -> str | None:
        """Format a single thread message. Returns None for file-only messages."""
        text = msg.get("text", "").strip()
        if not text:
            return None  # Skip file-only messages
        user_id = msg.get("user", "unknown")
        username = await self._resolve_user(user_id) if user_id != "unknown" else "unknown"
        ts = msg.get("ts", "")
        timestamp = _format_ts(ts)
        text = await self._resolve_mentions(text)
        return f"**{username}** ({timestamp}):\n{text}"

    async def _summarize_thread(
        self,
        formatted_messages: list[str],
        user_query: str | None,
        total_count: int,
    ) -> str:
        """Summarize a long thread using Haiku (direct API call, not agent loop)."""
        thread_text = "\n\n---\n\n".join(formatted_messages)

        focus = ""
        if user_query:
            focus = (
                f'\n\nThe user is asking: "{user_query}"\n'
                "Focus the summary on information relevant to this question."
            )

        prompt = (
            f"Summarize this Slack thread ({total_count} messages). "
            "Preserve key decisions, action items, and conclusions. "
            f"Include who said what for important points.{focus}"
            f"\n\n---\n\n{thread_text}"
        )

        try:
            client = anthropic.AsyncAnthropic(api_key=self._anthropic_api_key)
            response = await client.messages.create(
                model=self._settings.thread_summary_model,
                max_tokens=1024,
                messages=[{"role": "user", "content": prompt}],
            )
            summary = response.content[0].text
            return f"Thread summary ({total_count} messages):\n\n{summary}"
        except Exception as e:
            log.warning("Thread summarization failed, returning truncated: %s", e)
            # Fallback: return first 5 and last 5 messages
            head = formatted_messages[:5]
            tail = formatted_messages[-5:]
            return (
                f"Thread ({total_count} messages — summarization failed, showing first/last 5):\n\n"
                + "\n\n".join(head)
                + "\n\n... (messages omitted) ...\n\n"
                + "\n\n".join(tail)
            )


def _format_ts(ts: str) -> str:
    try:
        dt = datetime.fromtimestamp(float(ts))
        return dt.strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        return ts


def _extract_image_files(msg: dict) -> list[dict]:
    """Extract image file metadata from a message."""
    results = []
    for f in msg.get("files", []):
        mimetype = f.get("mimetype", "")
        if mimetype.startswith("image/"):
            results.append(
                {
                    "id": f.get("id", ""),
                    "name": f.get("name", f.get("id", "unknown")),
                }
            )
    return results
