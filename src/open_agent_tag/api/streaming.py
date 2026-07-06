"""SSE streaming utilities for the chat endpoint.

AISDKStreamFormatter: converts RunnerEvents to Vercel AI SDK v1 UI Message
    Stream SSE format.
MessagePersister: writes flat message rows to PostgreSQL during streaming.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from open_agent_tag.agents.events import (
    AgentStatus,
    Error,
    FileDiff,
    Result,
    RunnerEvent,
    StepFinish,
    StepStart,
    SubagentSpawn,
    TextDelta,
    ToolEnd,
    ToolStart,
    Waiting,
)
from open_agent_tag.agents.sdk_hooks import _unwrap_call_tool
from open_agent_tag.common.llm_settings import get_context_window_size as _get_context_window
from open_agent_tag.db.models.enums import MessageRole, MessageType
from open_agent_tag.db.repositories.message_repo import MessageRepository

log = structlog.get_logger("open_agent_tag.api.streaming")


# ── SSE helpers ───────────────────────────────────────────────────────────


def _sse_line(data: dict | str) -> str:
    """Format a single SSE data line."""
    if isinstance(data, str):
        return f"data: {data}\n\n"
    return f"data: {json.dumps(data, separators=(',', ':'))}\n\n"


# ── AISDKStreamFormatter ─────────────────────────────────────────────────


class AISDKStreamFormatter:
    """Converts RunnerEvents to Vercel AI SDK v1 UI Message Stream SSE lines.

    Each call to format_event() returns a list of SSE strings to yield.

    Protocol reference:
      https://sdk.vercel.ai/docs/ai-sdk-ui/stream-protocol
    """

    def __init__(self, message_id: str | None = None) -> None:
        self._message_id = message_id or str(uuid.uuid4())
        self._stream_id = str(uuid.uuid4())
        self._text_block_id: str | None = None
        self._text_block_open = False
        self._started = False
        self._event_seq: int = 0

    def format_start(self, conversation_id: int | None = None) -> list[str]:
        """Emit the initial start event followed by an optional conversation-id event.

        The AI SDK chunk schema is strict — the `start` event only accepts
        `{ type, messageId }`. Extra keys cause a validation error that silently
        drops the entire stream.

        We send conversationId as a separate `data-conversation-id` custom data
        event immediately after `start`. The frontend's `onData` handler picks
        it up just like any other data-* event.
        """
        self._started = True
        lines = [self._seq_line({"type": "start", "messageId": self._message_id})]
        if conversation_id is not None:
            lines.append(
                self._seq_line({
                    "type": "data-conversation-id",
                    "data": {
                        "conversationId": str(conversation_id),
                        "streamId": self._stream_id,
                    },
                })
            )
        return lines

    def _seq_line(self, data: dict | str) -> str:
        """Emit an SSE line and increment the internal sequence counter.

        The sequence number is tracked for the /status endpoint but NOT
        emitted as an SSE `id:` field — the Vercel AI SDK's custom stream
        parser does not handle standard SSE fields like `id:`.
        """
        self._event_seq += 1
        return _sse_line(data)

    @property
    def event_seq(self) -> int:
        """Current sequence number (for status endpoint)."""
        return self._event_seq

    @property
    def stream_id(self) -> str:
        return self._stream_id

    def format_event(self, event: RunnerEvent) -> list[str]:
        """Convert a single RunnerEvent to SSE lines."""
        lines: list[str] = []

        if isinstance(event, Waiting):
            lines.append(
                self._seq_line({
                    "type": "data-waiting",
                    "data": {
                        "reason": event.reason,
                        "retryAfterSeconds": event.retry_after_seconds,
                        "attempt": event.attempt,
                        "maxAttempts": event.max_attempts,
                    },
                })
            )
            return lines

        if isinstance(event, TextDelta):
            lines.extend(self._format_text_delta(event))

        elif isinstance(event, ToolStart):
            # Close any open text block before tool events
            lines.extend(self._close_text_block())
            lines.extend(self._format_tool_start(event))

        elif isinstance(event, ToolEnd):
            # Close any open text block so tool-output-available
            # doesn't arrive inside an unclosed text scope.
            lines.extend(self._close_text_block())
            lines.extend(self._format_tool_end(event))

        elif isinstance(event, SubagentSpawn):
            lines.extend(self._close_text_block())
            lines.append(
                self._seq_line(
                    {
                        "type": "data-subagent-spawn",
                        "data": {
                            "callId": event.call_id,
                            "agentType": event.agent_type,
                            "description": event.task_description,
                        },
                    }
                )
            )

        elif isinstance(event, AgentStatus):
            data: dict[str, Any] = {
                "agentId": event.agent_id,
                "agentName": event.agent_name,
                "status": event.status,
            }
            if event.progress:
                data["progress"] = event.progress
            if event.current_tool:
                data["currentTool"] = event.current_tool
            lines.append(self._seq_line({"type": "data-agent-status", "data": data}))

        elif isinstance(event, FileDiff):
            data = {
                "path": event.path,
                "status": event.status,
            }
            if event.language:
                data["language"] = event.language
            if event.hunks:
                data["hunks"] = event.hunks
            if event.additions:
                data["additions"] = event.additions
            if event.deletions:
                data["deletions"] = event.deletions
            lines.append(self._seq_line({"type": "data-file-diff", "data": data}))

        elif isinstance(event, StepStart):
            data = {"stepNumber": event.step_number}
            if event.snapshot:
                data["snapshot"] = event.snapshot
            lines.append(self._seq_line({"type": "data-step-start", "data": data}))

        elif isinstance(event, StepFinish):
            data = {
                "stepNumber": event.step_number,
                "reason": event.reason,
                "model": event.model,
                "costUsd": event.cost_usd,
                "tokensInput": event.tokens_input,
                "tokensOutput": event.tokens_output,
                "tokensCacheRead": event.tokens_cache_read,
                "tokensCacheWrite": event.tokens_cache_write,
            }
            if event.snapshot:
                data["snapshot"] = event.snapshot
            if event.files_changed:
                data["filesChanged"] = event.files_changed
            lines.append(self._seq_line({"type": "data-step-finish", "data": data}))

        elif isinstance(event, Result):
            lines.extend(self._close_text_block())
            lines.append(self._seq_line({
                "type": "data-result",
                "data": {
                    "totalCostUsd": event.total_cost_usd,
                    "lastModel": event.last_model,
                    "roundCount": event.round_count,
                    "contextTokens": event.context_tokens,
                    "contextWindowSize": _get_context_window(event.last_model),
                },
            }))
            lines.append(self._seq_line({"type": "finish"}))
            lines.append(self._seq_line("[DONE]"))

        elif isinstance(event, Error):
            lines.extend(self._close_text_block())
            if event.recoverable:
                # Recoverable error: custom event type so frontend can auto-recover.
                # finish + [DONE] are required to close the AI SDK reader cleanly;
                # the frontend detects the data-recoverable-error event and auto-reconnects.
                lines.append(self._seq_line({
                    "type": "data-recoverable-error",
                    "data": {"message": event.message},
                }))
                lines.append(self._seq_line({"type": "finish"}))
                lines.append(self._seq_line("[DONE]"))
            else:
                lines.append(self._seq_line({"type": "error", "errorText": event.message}))
                lines.append(self._seq_line("[DONE]"))

        return lines

    # ── Text block management ─────────────────────────────────────────

    def _format_text_delta(self, event: TextDelta) -> list[str]:
        lines: list[str] = []
        if not self._text_block_open:
            self._text_block_id = str(uuid.uuid4())
            lines.append(self._seq_line({"type": "text-start", "id": self._text_block_id}))
            self._text_block_open = True
        lines.append(
            self._seq_line(
                {
                    "type": "text-delta",
                    "id": self._text_block_id,
                    "delta": event.text,
                }
            )
        )
        return lines

    def _close_text_block(self) -> list[str]:
        if self._text_block_open and self._text_block_id:
            self._text_block_open = False
            return [self._seq_line({"type": "text-end", "id": self._text_block_id})]
        return []

    # ── Tool events ───────────────────────────────────────────────────

    def _format_tool_start(self, event: ToolStart) -> list[str]:
        short_name, effective_input = _unwrap_call_tool(event.tool_name, event.tool_input)
        lines = [
            self._seq_line(
                {
                    "type": "tool-input-start",
                    "toolCallId": event.call_id,
                    "toolName": short_name,
                }
            ),
            self._seq_line(
                {
                    "type": "tool-input-available",
                    "toolCallId": event.call_id,
                    "toolName": short_name,
                    "input": effective_input,
                }
            ),
        ]
        if event.subagent_call_id:
            lines.append(self._seq_line({
                "type": "data-tool-agent-map",
                "data": {
                    "toolCallId": event.call_id,
                    "subagentCallId": event.subagent_call_id,
                },
            }))
        return lines

    def _format_tool_end(self, event: ToolEnd) -> list[str]:
        output: Any = event.output
        if event.is_error:
            output = {"error": event.output}
        return [
            self._seq_line(
                {
                    "type": "tool-output-available",
                    "toolCallId": event.call_id,
                    "output": output,
                }
            )
        ]

    def format_title_update(self, title: str) -> list[str]:
        """Emit a custom SSE event with the generated conversation title.

        Sent after the last content event but before finish/[DONE].
        """
        return [
            self._seq_line(
                {
                    "type": "data-title-update",
                    "data": {"title": title},
                }
            )
        ]


# ── MessagePersister ─────────────────────────────────────────────────────


class MessagePersister:
    """Persists flat message rows to PostgreSQL during streaming.

    Creates its own DB session from the factory for explicit commit control.
    Accumulates text in memory — writes a single text message on finalize.

    Lifecycle:
      1. create_user_message() → commit
      2. handle_event() for each runner event → tool/status/etc messages written immediately
      3. finalize() on Result → writes text message + metadata → commit
      4. handle_error() on Error → writes partial text + error message → commit
    """

    def __init__(
        self,
        session_factory: async_sessionmaker,
        conversation_id: int,
        user_id: int,
        branch_id: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._conversation_id = conversation_id
        self._user_id = user_id
        self._branch_id = branch_id
        self._session: AsyncSession | None = None
        self._session_ctx = None  # context manager for cleanup
        self._msg_repo: MessageRepository | None = None

        # State
        self._text_buffer: list[str] = []
        self._next_sequence: int | None = None  # lazy-loaded, then incremented locally

    async def _ensure_session(self) -> tuple[AsyncSession, MessageRepository]:
        if self._session is None:
            self._session_ctx = self._session_factory()
            self._session = await self._session_ctx.__aenter__()
            self._msg_repo = MessageRepository(self._session)
        return self._session, self._msg_repo  # type: ignore[return-value]

    async def _get_next_seq(self) -> int:
        """Get the next sequence number. First call queries DB, subsequent calls increment locally."""
        if self._next_sequence is None:
            _, repo = await self._ensure_session()
            self._next_sequence = await repo.get_next_sequence(
                self._conversation_id, branch_id=self._branch_id
            )
        else:
            self._next_sequence += 1
        return self._next_sequence

    async def create_user_message(
        self, text: str, file_parts: list[dict] | None = None
    ) -> int:
        """Create the user message row + optional file part rows. Commits immediately."""
        session, repo = await self._ensure_session()
        seq = await self._get_next_seq()

        msg = await repo.create_message(
            conversation_id=self._conversation_id,
            role=MessageRole.USER,
            sequence=seq,
            msg_type=MessageType.TEXT,
            user_id=self._user_id,
            text=text,
            branch_id=self._branch_id,
        )
        if file_parts:
            for fp in file_parts:
                seq = await self._get_next_seq()
                await repo.create_message(
                    conversation_id=self._conversation_id,
                    role=MessageRole.USER,
                    sequence=seq,
                    msg_type=MessageType.FILE,
                    user_id=self._user_id,
                    text=json.dumps(fp),
                    branch_id=self._branch_id,
                )
        await session.commit()
        return msg.id

    async def _write_message(
        self,
        msg_type: MessageType,
        text: str | None = None,
        call_id: str | None = None,
        metadata: dict | None = None,
    ) -> int:
        """Create an assistant message row."""
        _, repo = await self._ensure_session()
        seq = await self._get_next_seq()

        msg = await repo.create_message(
            conversation_id=self._conversation_id,
            role=MessageRole.ASSISTANT,
            sequence=seq,
            msg_type=msg_type,
            user_id=self._user_id,
            text=text,
            call_id=call_id,
            metadata=metadata,
            branch_id=self._branch_id,
        )
        return msg.id

    async def handle_event(self, event: RunnerEvent) -> None:
        """Process a runner event for persistence."""
        if isinstance(event, TextDelta):
            self._text_buffer.append(event.text)

        elif isinstance(event, ToolStart):
            short_name, effective_input = _unwrap_call_tool(event.tool_name, event.tool_input)
            await self._write_message(
                MessageType.TOOL,
                text=json.dumps({
                    "call_id": event.call_id,
                    "tool_name": short_name,
                    "tool_input": effective_input,
                    "status": "running",
                    "subagent_name": event.subagent_name,
                }),
                call_id=event.call_id,
            )
            # Commit immediately so the "running" status survives disconnects
            session, _ = await self._ensure_session()
            await session.commit()

        elif isinstance(event, ToolEnd):
            _, repo = await self._ensure_session()
            await repo.update_tool_message(
                conversation_id=self._conversation_id,
                call_id=event.call_id,
                data_update={
                    "status": "error" if event.is_error else "completed",
                    "output": event.output,
                },
                branch_id=self._branch_id,
            )
            # Commit immediately so tool result survives disconnects
            session, _ = await self._ensure_session()
            await session.commit()

        elif isinstance(event, SubagentSpawn):
            await self._write_message(
                MessageType.SUBTASK,
                text=json.dumps({
                    "call_id": event.call_id,
                    "agent_type": event.agent_type,
                    "description": event.task_description,
                }),
            )

        elif isinstance(event, AgentStatus):
            await self._write_message(
                MessageType.AGENT_STATUS,
                text=json.dumps({
                    "agent_id": event.agent_id,
                    "agent_name": event.agent_name,
                    "status": event.status,
                    "progress": event.progress,
                    "current_tool": event.current_tool,
                }),
            )

        elif isinstance(event, FileDiff):
            await self._write_message(
                MessageType.FILE_DIFF,
                text=json.dumps({
                    "path": event.path,
                    "status": event.status,
                    "language": event.language,
                    "hunks": event.hunks,
                    "additions": event.additions,
                    "deletions": event.deletions,
                }),
            )

        elif isinstance(event, StepStart):
            await self._write_message(
                MessageType.STEP_START,
                text=json.dumps({
                    "step_number": event.step_number,
                    "snapshot": event.snapshot,
                }),
            )

        elif isinstance(event, StepFinish):
            await self._write_message(
                MessageType.STEP_FINISH,
                text=json.dumps({
                    "step_number": event.step_number,
                    "reason": event.reason,
                    "snapshot": event.snapshot,
                    "model": event.model,
                    "cost_usd": event.cost_usd,
                    "tokens_input": event.tokens_input,
                    "tokens_output": event.tokens_output,
                    "tokens_cache_read": event.tokens_cache_read,
                    "tokens_cache_write": event.tokens_cache_write,
                    "files_changed": event.files_changed,
                }),
            )

    async def finalize(self, result: Result) -> None:
        """Write accumulated text message + metadata, then commit."""
        session, repo = await self._ensure_session()

        metadata = {
            "context_tokens": result.context_tokens,
            "total_cost_usd": result.total_cost_usd,
            "round_count": result.round_count,
            "last_model": result.last_model,
            "usage": result.usage,
            "hud_text": result.hud_text,
        }
        if result.sdk_session_id:
            metadata["sdk_session_id"] = result.sdk_session_id

        # Write accumulated text as a single text message with metadata
        text = "".join(self._text_buffer) if self._text_buffer else None
        await self._write_message(
            MessageType.TEXT,
            text=text,
            metadata=metadata,
        )
        text_length = sum(len(t) for t in self._text_buffer)
        self._text_buffer.clear()
        await session.commit()

        log.info(
            "chat.persister.finalized",
            conversation_id=self._conversation_id,
            text_length=text_length,
        )

    async def handle_error(self, error: Error) -> None:
        """Write partial text + error message, then commit."""
        session, _ = await self._ensure_session()

        # Write any accumulated text
        if self._text_buffer:
            await self._write_message(
                MessageType.TEXT,
                text="".join(self._text_buffer),
            )
            self._text_buffer.clear()

        # Write error message
        await self._write_message(
            MessageType.ERROR,
            text=json.dumps({"message": error.message, "recoverable": error.recoverable}),
        )

        await session.commit()

    async def flush_uncommitted(self) -> None:
        """Commit any pending writes. Called on unexpected stream termination."""
        if self._session is not None:
            try:
                if self._text_buffer:
                    await self._write_message(
                        MessageType.TEXT,
                        text="".join(self._text_buffer),
                    )
                    self._text_buffer.clear()
                await self._session.commit()
            except asyncio.CancelledError:
                # Client disconnected — invalidate so pool discards the
                # connection instead of attempting a graceful terminate.
                try:
                    conn = await self._session.connection()
                    await conn.invalidate()
                except Exception:
                    pass
            except Exception:
                log.exception("persister.flush_uncommitted_failed")

    async def close(self) -> None:
        """Close the DB session.

        On CancelledError the connection is invalidated so the pool
        discards it without the noisy do_terminate error log.
        """
        if self._session is not None:
            try:
                await self._session.close()
            except asyncio.CancelledError:
                try:
                    conn = await self._session.connection()
                    await conn.invalidate()
                except Exception:
                    pass
            except Exception:
                pass
            self._session = None
            self._session_ctx = None
