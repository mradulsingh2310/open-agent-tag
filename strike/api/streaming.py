"""SSE streaming utilities for the chat endpoint.

AISDKStreamFormatter: converts RunnerEvents to Vercel AI SDK v1 UI Message
    Stream SSE format.
MessagePersister: dual-writes messages + parts to PostgreSQL during streaming.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strike.agents.events import (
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
)
from strike.agents.sdk_hooks import _unwrap_call_tool
from strike.db.models.enums import MessageRole, PartType
from strike.db.repositories.conversation_repo import ConversationRepository
from strike.db.repositories.message_repo import MessageRepository

log = structlog.get_logger("strike.api.streaming")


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
        self._text_block_id: str | None = None
        self._text_block_open = False
        self._started = False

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
        lines = [_sse_line({"type": "start", "messageId": self._message_id})]
        if conversation_id is not None:
            lines.append(
                _sse_line({
                    "type": "data-conversation-id",
                    "data": {"conversationId": str(conversation_id)},
                })
            )
        return lines

    def format_event(self, event: RunnerEvent) -> list[str]:
        """Convert a single RunnerEvent to SSE lines."""
        lines: list[str] = []

        if isinstance(event, TextDelta):
            lines.extend(self._format_text_delta(event))

        elif isinstance(event, ToolStart):
            # Close any open text block before tool events
            lines.extend(self._close_text_block())
            lines.extend(self._format_tool_start(event))

        elif isinstance(event, ToolEnd):
            lines.extend(self._format_tool_end(event))

        elif isinstance(event, SubagentSpawn):
            lines.extend(self._close_text_block())
            lines.append(
                _sse_line(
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
            lines.append(_sse_line({"type": "data-agent-status", "data": data}))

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
            lines.append(_sse_line({"type": "data-file-diff", "data": data}))

        elif isinstance(event, StepStart):
            data = {"stepNumber": event.step_number}
            if event.snapshot:
                data["snapshot"] = event.snapshot
            lines.append(_sse_line({"type": "data-step-start", "data": data}))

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
            lines.append(_sse_line({"type": "data-step-finish", "data": data}))

        elif isinstance(event, Result):
            lines.extend(self._close_text_block())
            # Note: title update event is injected by the chat endpoint
            # between the last event and finish/[DONE] — see format_title_update()
            lines.append(_sse_line({"type": "finish"}))
            lines.append(_sse_line("[DONE]"))

        elif isinstance(event, Error):
            lines.extend(self._close_text_block())
            lines.append(_sse_line({"type": "error", "errorText": event.message}))
            lines.append(_sse_line("[DONE]"))

        return lines

    # ── Text block management ─────────────────────────────────────────

    def _format_text_delta(self, event: TextDelta) -> list[str]:
        lines: list[str] = []
        if not self._text_block_open:
            self._text_block_id = str(uuid.uuid4())
            lines.append(_sse_line({"type": "text-start", "id": self._text_block_id}))
            self._text_block_open = True
        lines.append(
            _sse_line(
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
            return [_sse_line({"type": "text-end", "id": self._text_block_id})]
        return []

    # ── Tool events ───────────────────────────────────────────────────

    def _format_tool_start(self, event: ToolStart) -> list[str]:
        short_name, effective_input = _unwrap_call_tool(event.tool_name, event.tool_input)
        return [
            _sse_line(
                {
                    "type": "tool-input-start",
                    "toolCallId": event.call_id,
                    "toolName": short_name,
                }
            ),
            _sse_line(
                {
                    "type": "tool-input-available",
                    "toolCallId": event.call_id,
                    "toolName": short_name,
                    "input": effective_input,
                }
            ),
        ]

    def _format_tool_end(self, event: ToolEnd) -> list[str]:
        output: Any = event.output
        if event.is_error:
            output = {"error": event.output}
        return [
            _sse_line(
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
            _sse_line(
                {
                    "type": "data-title-update",
                    "data": {"title": title},
                }
            )
        ]


# ── MessagePersister ─────────────────────────────────────────────────────


class MessagePersister:
    """Persists messages and parts to PostgreSQL during streaming.

    Creates its own DB session from the factory for explicit commit control.
    Accumulates text in memory — writes a single text part on finalize.

    Lifecycle:
      1. create_user_message() → commit
      2. create_assistant_message() → flush (no commit yet)
      3. handle_event() for each runner event → tool parts written immediately
      4. finalize() on Result → writes text part + metadata → commit
      5. handle_error() on Error → writes error part → commit
    """

    def __init__(
        self,
        session_factory: async_sessionmaker,
        conversation_id: int,
        user_id: int,
    ) -> None:
        self._session_factory = session_factory
        self._conversation_id = conversation_id
        self._user_id = user_id
        self._session: AsyncSession | None = None
        self._session_ctx = None  # context manager for cleanup
        self._msg_repo: MessageRepository | None = None

        # State
        self._assistant_message_id: int | None = None
        self._text_buffer: list[str] = []
        self._part_sequence: int = 0
        self._user_message_id: int | None = None

    async def _ensure_session(self) -> tuple[AsyncSession, MessageRepository]:
        if self._session is None:
            self._session_ctx = self._session_factory()
            self._session = await self._session_ctx.__aenter__()
            self._msg_repo = MessageRepository(self._session)
        return self._session, self._msg_repo  # type: ignore[return-value]

    async def create_user_message(self, text: str) -> int:
        """Create the user message with a text part. Commits immediately."""
        session, repo = await self._ensure_session()
        seq = await repo.get_next_sequence(self._conversation_id)

        msg = await repo.create_message(
            conversation_id=self._conversation_id,
            role=MessageRole.USER,
            sequence=seq,
            user_id=self._user_id,
        )
        await repo.add_part(
            message_id=msg.id,
            conversation_id=self._conversation_id,
            sequence=1,
            part_type=PartType.TEXT,
            data={"text": text},
        )
        await session.commit()
        self._user_message_id = msg.id
        return msg.id

    async def create_assistant_message(self) -> int:
        """Create the assistant message row. Flushes but does NOT commit."""
        session, repo = await self._ensure_session()
        seq = await repo.get_next_sequence(self._conversation_id)

        msg = await repo.create_message(
            conversation_id=self._conversation_id,
            role=MessageRole.ASSISTANT,
            sequence=seq,
            user_id=0,
        )
        self._assistant_message_id = msg.id
        self._part_sequence = 0
        return msg.id

    async def handle_event(self, event: RunnerEvent) -> None:
        """Process a runner event for persistence."""
        if isinstance(event, TextDelta):
            self._text_buffer.append(event.text)

        elif isinstance(event, ToolStart):
            await self._write_tool_part(event)

        elif isinstance(event, ToolEnd):
            await self._update_tool_part(event)

        elif isinstance(event, SubagentSpawn):
            await self._write_subtask_part(event)

        elif isinstance(event, AgentStatus):
            await self._write_generic_part(
                PartType.AGENT_STATUS,
                {
                    "agent_id": event.agent_id,
                    "agent_name": event.agent_name,
                    "status": event.status,
                    "progress": event.progress,
                    "current_tool": event.current_tool,
                },
            )

        elif isinstance(event, FileDiff):
            await self._write_generic_part(
                PartType.FILE_DIFF,
                {
                    "path": event.path,
                    "status": event.status,
                    "language": event.language,
                    "hunks": event.hunks,
                    "additions": event.additions,
                    "deletions": event.deletions,
                },
            )

        elif isinstance(event, StepStart):
            await self._write_generic_part(
                PartType.STEP_START,
                {
                    "step_number": event.step_number,
                    "snapshot": event.snapshot,
                },
            )

        elif isinstance(event, StepFinish):
            await self._write_generic_part(
                PartType.STEP_FINISH,
                {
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
                },
            )

    async def finalize(self, result: Result) -> None:
        """Write accumulated text part + message metadata, then commit."""
        session, repo = await self._ensure_session()
        assert self._assistant_message_id is not None

        # Write accumulated text as a single part
        if self._text_buffer:
            self._part_sequence += 1
            await repo.add_part(
                message_id=self._assistant_message_id,
                conversation_id=self._conversation_id,
                sequence=self._part_sequence,
                part_type=PartType.TEXT,
                data={"text": "".join(self._text_buffer)},
            )

        # Update message metadata with Result fields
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

        await repo.update_message_metadata(self._assistant_message_id, metadata)
        await session.commit()

        log.info(
            "chat.persister.finalized",
            conversation_id=self._conversation_id,
            assistant_message_id=self._assistant_message_id,
            text_length=sum(len(t) for t in self._text_buffer),
            parts=self._part_sequence,
        )

    async def handle_error(self, error: Error) -> None:
        """Write partial text + error part, then commit."""
        session, repo = await self._ensure_session()
        if self._assistant_message_id is None:
            return

        # Write any accumulated text
        if self._text_buffer:
            self._part_sequence += 1
            await repo.add_part(
                message_id=self._assistant_message_id,
                conversation_id=self._conversation_id,
                sequence=self._part_sequence,
                part_type=PartType.TEXT,
                data={"text": "".join(self._text_buffer)},
            )

        # Write error part
        self._part_sequence += 1
        await repo.add_part(
            message_id=self._assistant_message_id,
            conversation_id=self._conversation_id,
            sequence=self._part_sequence,
            part_type=PartType.ERROR,
            data={"message": error.message, "recoverable": error.recoverable},
        )

        await session.commit()

    async def close(self) -> None:
        """Close the DB session."""
        if self._session_ctx:
            await self._session_ctx.__aexit__(None, None, None)
            self._session_ctx = None
            self._session = None

    # ── Internal helpers ──────────────────────────────────────────────

    async def _write_tool_part(self, event: ToolStart) -> None:
        _, repo = await self._ensure_session()
        assert self._assistant_message_id is not None
        self._part_sequence += 1
        short_name, effective_input = _unwrap_call_tool(event.tool_name, event.tool_input)
        await repo.add_part(
            message_id=self._assistant_message_id,
            conversation_id=self._conversation_id,
            sequence=self._part_sequence,
            part_type=PartType.TOOL,
            data={
                "call_id": event.call_id,
                "tool_name": short_name,
                "tool_input": effective_input,
                "status": "running",
                "subagent_name": event.subagent_name,
            },
        )

    async def _update_tool_part(self, event: ToolEnd) -> None:
        _, repo = await self._ensure_session()
        await repo.update_part_by_call_id(
            conversation_id=self._conversation_id,
            call_id=event.call_id,
            data_update={
                "status": "error" if event.is_error else "completed",
                "output": event.output,
            },
        )

    async def _write_subtask_part(self, event: SubagentSpawn) -> None:
        _, repo = await self._ensure_session()
        assert self._assistant_message_id is not None
        self._part_sequence += 1
        await repo.add_part(
            message_id=self._assistant_message_id,
            conversation_id=self._conversation_id,
            sequence=self._part_sequence,
            part_type=PartType.SUBTASK,
            data={
                "call_id": event.call_id,
                "agent_type": event.agent_type,
                "description": event.task_description,
            },
        )

    async def _write_generic_part(self, part_type: PartType, data: dict) -> None:
        """Write a part with arbitrary data. Used for new event types."""
        _, repo = await self._ensure_session()
        if self._assistant_message_id is None:
            return
        self._part_sequence += 1
        await repo.add_part(
            message_id=self._assistant_message_id,
            conversation_id=self._conversation_id,
            sequence=self._part_sequence,
            part_type=part_type,
            data=data,
        )
