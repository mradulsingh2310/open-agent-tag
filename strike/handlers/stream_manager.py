"""Slack streaming message manager for real-time tool progress.

Uses Slack's chat.startStream / appendStream / stopStream APIs to show
tool execution as a plan block with grouped task cards.  All methods are
fire-and-forget: streaming failures never crash the agent session.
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

            log.debug("chat.startStream called with kwargs: %s", kwargs)
            resp = await self._client.chat_startStream(**kwargs)
            log.debug("chat.startStream response: %s", resp)

            # Check for Slack API error response
            if resp and not resp.get("ok", True):
                error = resp.get("error", "unknown_error")
                log.warning("chat.startStream API error: %s, response: %s", error, resp)
                # Specific errors for missing recipient IDs
                if error in ("missing_recipient_team_id", "missing_recipient_user_id"):
                    log.error(
                        "Streaming requires recipient_team_id and recipient_user_id for channels. "
                        "team_id=%s, user_id=%s",
                        self._recipient_team_id,
                        self._recipient_user_id,
                    )
                return False

            # Slack API returns 'ts' not 'stream_id'
            self._stream_id = resp.get("ts") if resp else None
            if not self._stream_id:
                log.warning("chat.startStream returned no ts, full response: %s", resp)
                return False
            log.info("chat.startStream succeeded, stream ts: %s", self._stream_id)
            return True
        except AttributeError as exc:
            # API method doesn't exist (streaming not available on this workspace)
            log.info("Streaming unavailable - chat.startStream not found: %s", exc)
            return False
        except Exception as exc:
            log.warning("chat.startStream failed: %s", exc, exc_info=True)
            return False

    async def update_plan_title(self, title: str) -> None:
        """Dynamically change the plan block title (e.g. 'Searching codebase...')."""
        if not self.is_active:
            return
        try:
            await self._client.chat_appendStream(
                ts=self._stream_id,
                channel=self._channel,
                markdown_text="",
                chunks=[{"type": "plan_update", "title": title}],
            )
            log.info("Updated plan title: %s", title)
        except Exception:
            log.warning("update_plan_title failed", exc_info=True)

    async def append_text(self, text: str) -> None:
        """Append a markdown text chunk to the stream.

        Converts standard Markdown to Slack mrkdwn before sending (tables
        become code blocks, **bold** becomes *bold*, etc.).
        """
        if not self.is_active:
            return
        try:
            from strike.common.formatting.slack import markdown_to_mrkdwn

            text = markdown_to_mrkdwn(text)
            await self._client.chat_appendStream(
                ts=self._stream_id,
                channel=self._channel,
                markdown_text="",
                chunks=[{"type": "markdown_text", "text": text}],
            )
            log.info("Appended text chunk (%d chars)", len(text))
        except Exception:
            log.warning("append_text failed", exc_info=True)

    async def append_task(
        self,
        task_id: str,
        title: str,
        status: str = "in_progress",
        details: str = "",
        output: str = "",
        sources: list[dict[str, str]] | None = None,
    ) -> None:
        """Append or update a task card in the plan block.

        Args:
            task_id: Unique ID for this task card (e.g. tool_use_id).
            title: Human-readable title (e.g. "Searching for 'auth' in zeus...").
            status: One of "in_progress", "complete", "error".
            details: Optional extra text shown under the title.
            output: Tool output summary shown on completed cards.
            sources: GitHub permalink sources, e.g. [{"type":"url","url":"...","text":"repo/path"}].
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
            if output:
                chunk["output"] = output
            if sources:
                chunk["sources"] = sources
            log.debug("Task chunk to send: %s", chunk)
            # Slack SDK requires markdown_text even when sending chunks
            await self._client.chat_appendStream(
                ts=self._stream_id,
                channel=self._channel,
                markdown_text="",
                chunks=[chunk],
            )
            log.info("Appended task_update: %s status=%s", task_id, status)
        except Exception:
            log.warning("append_task failed", exc_info=True)

    async def append_subagent_spawn(self, task_id: str, agent_type: str) -> None:
        """Show a 'Delegating to {agent_type}...' card when a subagent is invoked."""
        await self.append_task(
            task_id=f"spawn_{task_id}",
            title=f"Delegating to {agent_type}...",
            status="in_progress",
        )

    async def complete_subagent_spawn(self, task_id: str, agent_type: str) -> None:
        """Mark a subagent spawn card as complete."""
        await self.append_task(
            task_id=f"spawn_{task_id}",
            title=f"Delegated to {agent_type}",
            status="complete",
        )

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
            log.info("Stream stopped: ts=%s", self._stream_id)
        except Exception:
            log.debug("stop failed", exc_info=True)


# -- Phase detection for dynamic plan titles ---------------------------------

_PHASE_MAP: dict[str, str] = {
    "search_code": "Searching codebase...",
    "search_confluence": "Searching codebase...",
    "memory_search": "Searching codebase...",
    "read_file": "Reading files...",
    "list_files": "Reading files...",
    "read_confluence_page": "Reading files...",
    "get_pull_request": "Reading files...",
    "Write": "Implementing changes...",
    "Edit": "Implementing changes...",
    "Bash": "Implementing changes...",
}


def detect_phase(tool_name: str, tool_input: dict[str, Any] | None = None) -> str | None:
    """Map a tool name to a plan-title phase string, or None if unmapped.

    The ``Task`` tool is handled specially — its phase includes the subagent type.
    """
    short = tool_name.removeprefix("mcp__strike__")

    if short == "Task":
        agent_type = (tool_input or {}).get("subagent_type", "subagent")
        return f"Delegating to {agent_type}..."

    return _PHASE_MAP.get(short)
