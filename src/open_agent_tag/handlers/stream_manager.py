"""Slack streaming message manager for real-time tool progress.

Uses Slack's chat.startStream / appendStream / stopStream APIs to show
tool execution as a plan block with grouped task cards.  All methods are
fire-and-forget: streaming failures never crash the agent session.

Segments: each stream is divided into alternating THINKING and TOOLS segments.
Text appends → THINKING segment; task appends → TOOLS segment.  Segments are
separated by dividers in the final stopped message.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

log = logging.getLogger("open_agent_tag.stream_manager")

# ContextVar lets SDK hooks access the active stream without parameter threading
current_stream: ContextVar["StreamSession | None"] = ContextVar("current_stream", default=None)

# Re-exported from open_agent_tag.common.context (canonical location)
from open_agent_tag.common.context import current_subagent  # noqa: E402, F401

# Global registry: thread_ts → active StreamSession.
# Allows cancel handlers (running in different task contexts) to stop streams.
_active_streams: dict[str, "StreamSession"] = {}


def register_stream(thread_ts: str, stream: "StreamSession") -> None:
    _active_streams[thread_ts] = stream


def unregister_stream(thread_ts: str) -> None:
    _active_streams.pop(thread_ts, None)


def get_active_stream(thread_ts: str) -> "StreamSession | None":
    return _active_streams.get(thread_ts)


class SegmentKind(str, Enum):
    THINKING = "thinking"
    TOOLS = "tools"


@dataclass
class Segment:
    kind: SegmentKind
    text_chunks: list[str] = field(default_factory=list)  # for THINKING
    tasks: list[dict] = field(default_factory=list)  # for TOOLS
    section_name: str = "Main Agent"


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
        self._paused = False
        # Segment tracking
        self._segments: list[Segment] = []
        self._current_segment: Segment | None = None
        self._current_section_name: str = "Main Agent"

    @property
    def is_active(self) -> bool:
        return self._stream_id is not None and not self._stopped

    async def start(self, task_display_mode: str = "plan") -> bool:
        """Start a streaming message. Returns True on success."""
        try:
            kwargs: dict[str, Any] = {
                "channel": self._channel,
                "thread_ts": self._thread_ts,
                "task_display_mode": task_display_mode,
            }
            if self._recipient_team_id:
                kwargs["recipient_team_id"] = self._recipient_team_id
            if self._recipient_user_id:
                kwargs["recipient_user_id"] = self._recipient_user_id

            log.debug("chat.startStream called with kwargs: %s", kwargs)
            resp = await self._client.chat_startStream(**kwargs)
            log.debug("chat.startStream response: %s", resp)

            if resp and not resp.get("ok", True):
                error = resp.get("error", "unknown_error")
                log.warning("chat.startStream API error: %s, response: %s", error, resp)
                if error in ("missing_recipient_team_id", "missing_recipient_user_id"):
                    log.error(
                        "Streaming requires recipient_team_id and recipient_user_id for channels. "
                        "team_id=%s, user_id=%s",
                        self._recipient_team_id,
                        self._recipient_user_id,
                    )
                return False

            self._stream_id = resp.get("ts") if resp else None
            if not self._stream_id:
                log.warning("chat.startStream returned no ts, full response: %s", resp)
                return False
            log.info("chat.startStream succeeded, stream ts: %s", self._stream_id)
            return True
        except AttributeError as exc:
            log.info("Streaming unavailable - chat.startStream not found: %s", exc)
            return False
        except Exception as exc:
            log.warning("chat.startStream failed: %s", exc, exc_info=True)
            return False

    async def update_plan_title(self, title: str) -> None:
        """Dynamically change the plan block title."""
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

    # -- Segment lifecycle -------------------------------------------------

    def _close_current_segment(self) -> None:
        """Mark the current segment as done and clear the pointer."""
        self._current_segment = None

    def _ensure_thinking_segment(self) -> None:
        """Switch to a THINKING segment if we're not already in one."""
        if self._current_segment and self._current_segment.kind == SegmentKind.THINKING:
            return
        self._close_current_segment()
        seg = Segment(kind=SegmentKind.THINKING)
        self._segments.append(seg)
        self._current_segment = seg

    def _ensure_tools_segment(self) -> None:
        """Switch to a TOOLS segment for the current section if needed.

        A new TOOLS segment is created when:
        - there is no current segment, or
        - current segment is THINKING, or
        - current segment is TOOLS but for a different section.
        """
        if (
            self._current_segment
            and self._current_segment.kind == SegmentKind.TOOLS
            and self._current_segment.section_name == self._current_section_name
        ):
            return
        self._close_current_segment()
        seg = Segment(kind=SegmentKind.TOOLS, section_name=self._current_section_name)
        self._segments.append(seg)
        self._current_segment = seg

    async def start_section(self, name: str) -> None:
        """Switch to a new agent section (e.g. subagent name).

        Closes any open TOOLS segment so the next tool use starts a fresh
        grouped block under the new section name.
        """
        self._current_section_name = name
        if self._current_segment and self._current_segment.kind == SegmentKind.TOOLS:
            self._close_current_segment()
        await self.update_plan_title(name)

    # -- Content appending -------------------------------------------------

    async def append_text(self, text: str) -> None:
        """Append a markdown text chunk to the THINKING segment.

        Records the chunk for final block construction and sends it live.
        """
        self._ensure_thinking_segment()
        if self._current_segment:
            self._current_segment.text_chunks.append(text)

        if not self.is_active:
            return
        try:
            from open_agent_tag.common.formatting.slack import markdown_to_mrkdwn

            mrkdwn_text = markdown_to_mrkdwn(text)
            await self._client.chat_appendStream(
                ts=self._stream_id,
                channel=self._channel,
                markdown_text="",
                chunks=[{"type": "markdown_text", "text": mrkdwn_text}],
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
        """Append or update a task card in the TOOLS segment.

        If the task_id already exists in any segment it is updated in-place.
        If it's a new task the current TOOLS segment receives it.
        """
        if not self._record_task_update(task_id, title, status, output, sources):
            # New task: ensure we are in a tools segment first
            self._ensure_tools_segment()
            entry: dict[str, Any] = {"task_id": task_id, "title": title, "status": status}
            if output:
                entry["output"] = output
            if sources:
                entry["sources"] = sources
            if self._current_segment:
                self._current_segment.tasks.append(entry)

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
            await self._client.chat_appendStream(
                ts=self._stream_id,
                channel=self._channel,
                markdown_text="",
                chunks=[chunk],
            )
            log.info("Appended task_update: %s status=%s", task_id, status)
        except Exception as exc:
            exc_str = str(exc)
            if "message_not_in_streaming_state" in exc_str:
                log.debug("append_task skipped — stream already stopped: %s", exc)
            else:
                log.warning("append_task failed", exc_info=True)

    def _record_task_update(
        self,
        task_id: str,
        title: str,
        status: str,
        output: str = "",
        sources: list[dict[str, str]] | None = None,
    ) -> bool:
        """Update an existing task in any TOOLS segment. Returns True if found."""
        for seg in self._segments:
            if seg.kind != SegmentKind.TOOLS:
                continue
            for t in seg.tasks:
                if t["task_id"] == task_id:
                    t["title"] = title
                    t["status"] = status
                    if output:
                        t["output"] = output
                    if sources:
                        t["sources"] = sources
                    return True
        return False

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

    # -- Stop / pause ------------------------------------------------------

    def _flush_chunks(self) -> list[dict[str, Any]]:
        """Build task_update chunks to coerce all in-progress tasks to complete."""
        return [
            {"type": "task_update", "id": t["task_id"], "title": t["title"], "status": "complete"}
            for seg in self._segments
            if seg.kind == SegmentKind.TOOLS
            for t in seg.tasks
            if t["status"] == "in_progress"
        ]

    async def stop_for_pause(self) -> None:
        """Stop the stream at a blocking pause point (e.g. AskUserQuestion).

        Shows a pause indicator before finalising so the user knows the stream
        is waiting for their input.
        """
        if not self.is_active:
            return
        self._stopped = True
        self._paused = True

        flush_chunks = self._flush_chunks()
        if flush_chunks:
            try:
                await self._client.chat_appendStream(
                    ts=self._stream_id,
                    channel=self._channel,
                    markdown_text="",
                    chunks=flush_chunks,
                )
            except Exception:
                log.debug("flush before pause failed", exc_info=True)

        try:
            await self._client.chat_appendStream(
                ts=self._stream_id,
                channel=self._channel,
                markdown_text="",
                chunks=[{"type": "markdown_text", "text": "⏸ _Paused — waiting for input_"}],
            )
        except Exception:
            log.debug("pause indicator append failed", exc_info=True)

        try:
            blocks = self._build_final_blocks()
            pause_block = {
                "type": "section",
                "text": {"type": "mrkdwn", "text": "⏸ _Paused — waiting for input_"},
            }
            if blocks:
                blocks.append({"type": "divider"})
            blocks.append(pause_block)
            kwargs: dict[str, Any] = {"ts": self._stream_id, "channel": self._channel}
            if blocks:
                kwargs["blocks"] = blocks
            await self._client.chat_stopStream(**kwargs)
            log.info("Stream paused: ts=%s", self._stream_id)
        except Exception:
            log.debug("stop_for_pause failed", exc_info=True)

    async def stop(self) -> None:
        """Finalize the streaming message with alternating section/plan blocks."""
        if not self.is_active:
            return
        self._stopped = True

        flush_chunks = self._flush_chunks()
        if flush_chunks:
            try:
                await self._client.chat_appendStream(
                    ts=self._stream_id,
                    channel=self._channel,
                    markdown_text="",
                    chunks=flush_chunks,
                )
            except Exception:
                log.debug("flush before stop failed", exc_info=True)

        try:
            blocks = self._build_final_blocks()
            kwargs: dict[str, Any] = {"ts": self._stream_id, "channel": self._channel}
            if blocks:
                kwargs["blocks"] = blocks
            await self._client.chat_stopStream(**kwargs)
            log.info("Stream stopped: ts=%s, blocks=%d", self._stream_id, len(blocks))
        except Exception:
            log.debug("stop failed", exc_info=True)

    def _build_final_blocks(self) -> list[dict[str, Any]]:
        """Build alternating section/plan blocks — one per non-empty segment."""
        content_blocks: list[dict[str, Any]] = []

        for seg in self._segments:
            if seg.kind == SegmentKind.THINKING:
                text = "\n".join(seg.text_chunks).strip()
                if not text:
                    continue
                content_blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})
            elif seg.kind == SegmentKind.TOOLS:
                tasks: list[dict[str, Any]] = []
                for t in seg.tasks:
                    status = "complete" if t["status"] == "in_progress" else t["status"]
                    card: dict[str, Any] = {
                        "type": "task_card",
                        "task_id": t["task_id"],
                        "title": t["title"],
                        "status": status,
                    }
                    if t.get("output"):
                        card["output"] = _rich_text(t["output"])
                    if t.get("sources"):
                        card["sources"] = t["sources"]
                    tasks.append(card)
                if not tasks:
                    continue
                content_blocks.append(
                    {
                        "type": "plan",
                        "title": {"type": "plain_text", "text": seg.section_name},
                        "tasks": tasks,
                    }
                )

        # Interleave dividers between content blocks
        blocks: list[dict[str, Any]] = []
        for i, b in enumerate(content_blocks):
            if i > 0:
                blocks.append({"type": "divider"})
            blocks.append(b)
        return blocks


def _rich_text(text: str) -> dict[str, Any]:
    """Build a Slack rich_text block from plain text."""
    return {
        "type": "rich_text",
        "elements": [
            {
                "type": "rich_text_section",
                "elements": [{"type": "text", "text": text}],
            }
        ],
    }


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
    """Map a tool name to a plan-title phase string, or None if unmapped."""
    short = tool_name.removeprefix("mcp__open_agent_tag__")

    if short == "Task":
        agent_type = (tool_input or {}).get("subagent_type", "subagent")
        return f"Delegating to {agent_type}..."

    return _PHASE_MAP.get(short)
