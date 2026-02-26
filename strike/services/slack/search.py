"""Slack search mixin — workspace message search via user token."""

from __future__ import annotations

import logging
import re
from datetime import datetime

from slack_sdk.errors import SlackApiError

from strike.common.retry import RateLimitError, retry

log = logging.getLogger("strike.slack_context.search")

# Matches: <@U123> or legacy <@U123|username>
_USER_MENTION_RE = re.compile(r"<@(U[A-Z0-9]+)(?:\|[^>]+)?>")
_MAX_MESSAGE_CHARS = 2000


class SlackSearchMixin:
    """Mixin providing Slack search via the user token."""

    @retry()
    async def search_messages(
        self,
        query: str,
        count: int = 20,
        sort: str = "timestamp",
    ) -> str:
        """Search Slack messages using the search.messages API.

        Supports Slack search modifiers: in:#channel, from:@user,
        before:YYYY-MM-DD, after:YYYY-MM-DD, is:thread, has:link, etc.
        """
        effective_count = min(count, self._settings.max_search_results)

        try:
            resp = await self._user_client.search_messages(
                query=query,
                count=effective_count,
                sort=sort,
                sort_dir="desc",
            )
        except SlackApiError as e:
            if e.response.status_code == 429:
                retry_after = float(e.response.headers.get("Retry-After", 5))
                raise RateLimitError("Slack search 429", retry_after=retry_after)
            return f"Slack search failed: {e.response['error']}"

        matches = resp.get("messages", {}).get("matches", [])
        if not matches:
            return f"No messages found for: {query}"

        lines = []
        for msg in matches[:effective_count]:
            lines.append(await self._format_search_result(msg))

        total = resp.get("messages", {}).get("total", len(matches))
        header = f"Found {total} results (showing {len(lines)}):\n"
        return header + "\n\n".join(lines)

    async def _format_search_result(self, msg: dict) -> str:
        """Format a single search result for display."""
        text = msg.get("text", "")
        # Resolve user mentions
        text = await self._resolve_mentions(text)
        # Truncate
        if len(text) > _MAX_MESSAGE_CHARS:
            text = text[:_MAX_MESSAGE_CHARS] + "..."

        channel_name = msg.get("channel", {}).get("name", "unknown")
        user_id = msg.get("user", "") or msg.get("username", "unknown")
        username = await self._resolve_user(user_id) if user_id.startswith("U") else user_id
        permalink = msg.get("permalink", "")
        ts = msg.get("ts", "")
        timestamp = _format_ts(ts)

        # Thread indicator
        reply_count = msg.get("reply_count", 0)
        thread_info = f" ({reply_count} replies)" if reply_count else ""

        # Image indicators
        files = msg.get("files", [])
        image_indicators = _extract_image_indicators(files)

        parts = [
            f"**#{channel_name}** — {username} — {timestamp}{thread_info}",
            text,
        ]
        if image_indicators:
            parts.append(image_indicators)
        if permalink:
            parts.append(f"<{permalink}|View in Slack>")

        return "\n".join(parts)

    async def _resolve_mentions(self, text: str) -> str:
        """Replace <@U123> or <@U123|name> mentions with display names."""
        # Find all unique user IDs in the text (regex captures UID from both formats)
        user_ids = _USER_MENTION_RE.findall(text)
        for uid in set(user_ids):
            name = await self._resolve_user(uid)
            # Replace both formats: <@UID> or <@UID|username>
            # Pattern matches the full mention with optional |name suffix
            text = re.sub(rf"<@{re.escape(uid)}(?:\|[^>]+)?>", f"@{name}", text)
        return text


def _format_ts(ts: str) -> str:
    """Convert Slack timestamp to readable date."""
    try:
        dt = datetime.fromtimestamp(float(ts))
        return dt.strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        return ts


def _extract_image_indicators(files: list[dict]) -> str:
    """Build [Image: ...] indicators for image files in a message."""
    images = []
    for f in files:
        mimetype = f.get("mimetype", "")
        if mimetype.startswith("image/"):
            name = f.get("name", f.get("id", "unknown"))
            file_id = f.get("id", "")
            images.append(f"[Image: {name} (file_id: {file_id})]")
    return "\n".join(images)
