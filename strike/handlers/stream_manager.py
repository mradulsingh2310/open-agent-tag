"""Slack streaming message manager for real-time tool progress.

Uses Slack's chat.startStream / appendStream / stopStream APIs to show
tool execution as timeline cards.  All methods are fire-and-forget:
streaming failures never crash the agent session.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Any

log = logging.getLogger("strike.stream_manager")

# ContextVar lets SDK hooks access the active stream without parameter threading
current_stream: ContextVar["StreamSession | None"] = ContextVar(
    "current_stream", default=None
)

current_subagent: ContextVar[str | None] = ContextVar("current_subagent", default=None)


class StreamSession:
    """Lifecycle wrapper for a single Slack streaming message."""

    def __init__(
        self,
        client: Any,
        channel: str,
        thread_ts: str,
        recipient_team_id: str | None = None,
        recipient_user_id: str | None = None,
    ) -> None:
        self._client = client
        self._channel = channel
        self._thread_ts = thread_ts
        self._recipient_team_id = recipient_team_id
        self._recipient_user_id = recipient_user_id
        self._stream_id: str | None = None
        self._stopped = False

    @property
    def is_active(self) -> bool:
        return self._stream_id is not None and not self._stopped

    async def start(self, task_display_mode: str = "timeline") -> bool:
        """Start a streaming message. Returns True on success."""
        try:
            kwargs: dict[str, Any] = {
                "channel": self._channel,
                "thread_ts": self._thread_ts,
                "task_display_mode": task_display_mode,
            }
            # Add required recipient IDs if available
            if self._recipient_team_id:
                kwargs["recipient_team_id"] = self._recipient_team_id
            if self._recipient_user_id:
                kwargs["recipient_user_id"] = self._recipient_user_id

            resp = await self._client.chat_startStream(**kwargs)
            # Slack API returns 'ts' not 'stream_id'
            self._stream_id = resp.get("ts")
            if not self._stream_id:
                log.warning("chat.startStream returned no ts")
                return False
            return True
        except (AttributeError, Exception) as exc:
            log.info("Streaming unavailable: %s", exc)
            return False

    async def append_text(self, text: str) -> None:
        """Append a markdown text chunk to the stream."""
        if not self.is_active:
            return
        try:
            # Slack API uses 'ts' not 'stream_id'
            await self._client.chat_appendStream(
                ts=self._stream_id,
                channel=self._channel,
                chunks=[{"type": "markdown_text", "text": text}],
            )
        except Exception:
            log.debug("append_text failed", exc_info=True)

    async def append_task(
        self,
        task_id: str,
        title: str,
        status: str = "in_progress",
        details: str = "",
    ) -> None:
        """Append or update a task card in the timeline.

        Args:
            task_id: Unique ID for this task card (e.g. tool_use_id).
            title: Human-readable title (e.g. "Searching for 'auth' in zeus...").
            status: One of "in_progress", "complete", "error".
            details: Optional extra text shown under the title.
        """
        if not self.is_active:
            return
        try:
            chunk: dict[str, Any] = {
                "type": "task_update",
                "id": task_id,
                "title": title,
                "status": status,
            }
            if details:
                chunk["details"] = details
            # Slack API uses 'ts' not 'stream_id'
            await self._client.chat_appendStream(
                ts=self._stream_id,
                channel=self._channel,
                chunks=[chunk],
            )
        except Exception:
            log.debug("append_task failed", exc_info=True)

    async def stop(self) -> None:
        """Finalize the streaming message."""
        if not self.is_active:
            return
        self._stopped = True
        try:
            # Slack API uses 'ts' not 'stream_id'
            await self._client.chat_stopStream(
                ts=self._stream_id,
                channel=self._channel,
            )
        except Exception:
            log.debug("stop failed", exc_info=True)
