"""Slack permalink resolver mixin."""

from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, urlparse

from slack_sdk.errors import SlackApiError

from open_agent_tag.common.retry import RateLimitError, retry

log = logging.getLogger("open_agent_tag.slack_context.links")

# Matches: https://workspace.slack.com/archives/C01234/p1234567890123456
# Also with optional query params like ?thread_ts=...
PERMALINK_RE = re.compile(r"https://[^/]+\.slack\.com/archives/([A-Z0-9]+)/p(\d{10})(\d{6})")


def parse_permalink(url: str) -> tuple[str, str, str | None]:
    """Parse a Slack permalink into (channel_id, message_ts, thread_ts).

    The `p` prefix timestamp format is digits without a dot:
    p1234567890123456 → "1234567890.123456"

    Returns:
        (channel_id, message_ts, thread_ts or None)
    """
    m = PERMALINK_RE.search(url)
    if not m:
        raise ValueError(f"Not a valid Slack permalink: {url}")

    channel_id = m.group(1)
    ts_whole = m.group(2)
    ts_frac = m.group(3)
    message_ts = f"{ts_whole}.{ts_frac}"

    # Check for ?thread_ts= query param
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    thread_ts = qs.get("thread_ts", [None])[0]

    return channel_id, message_ts, thread_ts


class SlackLinksMixin:
    """Mixin providing Slack permalink resolution."""

    @retry()
    async def resolve_link(self, url: str) -> str:
        """Resolve a Slack permalink to message content + thread context."""
        try:
            channel_id, message_ts, thread_ts = parse_permalink(url)
        except ValueError as e:
            return str(e)

        # Determine the actual thread root
        # If thread_ts is present, the link points to a reply in a thread
        effective_thread_ts = thread_ts or message_ts

        try:
            resp = await self._bot_client.conversations_replies(
                channel=channel_id,
                ts=effective_thread_ts,
                limit=1,
                inclusive=True,
            )
        except SlackApiError as e:
            if e.response.status_code == 429:
                retry_after = float(e.response.headers.get("Retry-After", 5))
                raise RateLimitError("Slack link 429", retry_after=retry_after)
            error = e.response["error"]
            if error == "channel_not_found":
                return (
                    f"Cannot resolve link: channel {channel_id} not found. "
                    "The bot may not be invited to this channel."
                )
            return f"Failed to resolve Slack link: {error}"

        messages = resp.get("messages", [])
        if not messages:
            return "Could not find the linked message."

        # Format the target message
        target = messages[0]
        user_id = target.get("user", "unknown")
        username = await self._resolve_user(user_id) if user_id != "unknown" else "unknown"
        text = target.get("text", "")
        text = await self._resolve_mentions(text)

        reply_count = target.get("reply_count", 0)

        parts = [f"**{username}** said:\n{text}"]

        # If this message has replies, offer to read the full thread
        if reply_count:
            parts.append(
                f"\nThis message has {reply_count} replies. "
                f"Use `read_slack_thread` with channel={channel_id}, "
                f"thread_ts={effective_thread_ts} to read the full thread."
            )

        # If the link was to a specific reply, note it
        if thread_ts and message_ts != thread_ts:
            parts.insert(0, f"(Reply in thread — thread root: {thread_ts})")

        return "\n".join(parts)
