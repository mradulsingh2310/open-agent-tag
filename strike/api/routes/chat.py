"""POST /api/v1/chat — SSE streaming chat endpoint."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import AsyncGenerator

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strike.agents.events import Error, Result, TextDelta, ToolEnd, ToolStart, Waiting
from strike.agents.runner import derive_file_diff, run_agent
from strike.api.deps import get_current_user, get_session_factory
from strike.api.schemas import ChatRequest
from strike.api.streaming import AISDKStreamFormatter, MessagePersister
from strike.common.context import current_conversation_id, current_question_emitter, current_user_id
from strike.common.flags import MessageFlags
from strike.common.sse_emitter import current_tool_emitter
from strike.db.engine import get_session
from strike.db.models.enums import ConversationSource, ConversationStatus
from strike.db.models.user import User
from strike.db.repositories.conversation_repo import ConversationRepository

log = structlog.get_logger("strike.api.chat")

router = APIRouter()


# ── Stream status registry (in-memory, single-process) ────────────────


@dataclass
class StreamState:
    stream_id: str
    last_seq: int = 0
    last_event_type: str = ""
    started_at: float = field(default_factory=time.monotonic)
    last_event_at: float = field(default_factory=time.monotonic)
    recoverable_error: bool = False


_active_streams: dict[int, StreamState] = {}


@router.get("/chat/{conversation_id}/status")
async def stream_status(
    conversation_id: int,
    user: "User" = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Check if a stream is currently active for this conversation."""
    conv_repo = ConversationRepository(session)
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=403, detail="Access denied")

    state = _active_streams.get(conversation_id)
    if state is None:
        return {
            "stream_active": False,
            "last_seq": 0,
            "last_event_type": "",
            "recoverable_error": False,
        }
    return {
        "stream_active": True,
        "stream_id": state.stream_id,
        "last_seq": state.last_seq,
        "last_event_type": state.last_event_type,
        "recoverable_error": state.recoverable_error,
    }


async def _generate_title_bg(
    title_generator,
    user_message: str,
    assistant_response: str,
    conversation_id: int,
    session_factory,
):
    """Background task: generate title and save to DB. Never blocks the stream."""
    try:
        title = await title_generator.generate(
            user_message=user_message,
            assistant_response=assistant_response,
        )
        async with session_factory() as session:
            repo = ConversationRepository(session)
            await repo.update_title(conversation_id, title)
            await session.commit()
        log.info("chat.title_generated_bg", conversation_id=conversation_id, title=title)
    except Exception:
        log.exception("chat.bg_title_failed", conversation_id=conversation_id)


@router.post("/chat")
async def chat(
    body: ChatRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    session_factory: async_sessionmaker = Depends(get_session_factory),
):
    """Stream a chat response using SSE (Vercel AI SDK v1 UI Message Stream).

    - If ``conversation_id`` is omitted, creates a new conversation.
    - Returns HTTP errors for validation failures (404, 403).
    - Once streaming starts, errors are sent as SSE error events.
    """
    services = request.app.state.services

    # ── Extract message text (supports both simple and AI SDK format) ─
    try:
        user_message = body.resolve_message_text()
    except ValueError:
        raise HTTPException(status_code=422, detail="No message text found in request")

    file_parts = body.resolve_file_parts()
    resolved_conv_id = body.resolve_conversation_id()

    # ── Resolve or create conversation ────────────────────────────────
    conv_repo = ConversationRepository(session)

    if resolved_conv_id is not None:
        conversation = await conv_repo.get_by_id(resolved_conv_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

        role = await conv_repo.check_access(resolved_conv_id, user.id)
        if role is None:
            raise HTTPException(status_code=403, detail="Access denied")
    else:
        conversation = await conv_repo.create(
            owner_id=user.id,
            source=ConversationSource.WEB,
        )
        # Commit so the conversation is visible to the streaming session
        await session.commit()

    conversation_id = conversation.id

    log.info(
        "chat.request",
        user_id=user.id,
        conversation_id=conversation_id,
        model=body.model,
        plan_mode=body.plan_mode,
        new_conversation=resolved_conv_id is None,
    )

    # ── Build runner flags ────────────────────────────────────────────
    flags = MessageFlags(
        plan_mode=body.plan_mode,
        model=body.model,
        thinking=body.thinking if body.thinking is not None else False,
        thinking_budget=body.thinking_budget,
        raw_query=user_message,
        plan_text=body.plan_text if body.approve_plan else None,
    )

    # Persist user's model preference for "last used" behavior
    if body.model or body.thinking is not None:
        if body.model:
            user.preferred_model = body.model
        if body.thinking is not None:
            user.preferred_thinking_enabled = body.thinking
        if body.thinking_budget:
            user.preferred_thinking_budget = body.thinking_budget
        session.add(user)
        await session.commit()

    # ── Set user context for tool dispatch (memory, etc.) ────────────
    current_user_id.set(user.id)

    # ── Determine if title generation should run ────────────────────────
    needs_title = (
        conversation.title is None
        and conversation.source in (ConversationSource.WEB, ConversationSource.DESKTOP)
        and getattr(services, "title_generator", None) is not None
    )

    # ── Stream generator ──────────────────────────────────────────────
    async def _stream() -> AsyncGenerator[str, None]:
        formatter = AISDKStreamFormatter()
        persister = MessagePersister(
            session_factory=session_factory,
            conversation_id=conversation_id,
            user_id=user.id,
        )
        accumulated_text = ""

        # ── ContextVar emitter: hooks push SSE lines here ──────────
        hook_sse_queue: asyncio.Queue[str] = asyncio.Queue()

        async def _web_tool_emitter(event):
            """Hook callback: format event to SSE and push to queue."""
            for line in formatter.format_event(event):
                await hook_sse_queue.put(line)

        async def _web_question_emitter(questions: list, conv_id: str) -> None:
            """Push a question SSE event to the client."""
            line = formatter._seq_line({
                "type": "data-question",
                "data": {
                    "conversationId": conv_id,
                    "questions": questions,
                },
            })
            log.info("_web_question_emitter: pushing data-question to hook_sse_queue, conv_id=%s, queue_size_before=%d", conv_id, hook_sse_queue.qsize())
            await hook_sse_queue.put(line)
            log.info("_web_question_emitter: push succeeded, queue_size_after=%d", hook_sse_queue.qsize())

        token = current_tool_emitter.set(_web_tool_emitter)
        conv_id_token = current_conversation_id.set(conversation_id)
        question_emitter_token = current_question_emitter.set(_web_question_emitter)

        # ── Dual-generator merge infrastructure ────────────────────
        merge_queue: asyncio.Queue[tuple[str, object] | None] = asyncio.Queue()

        async def _hook_sse_pump():
            """Pump hook SSE lines into merge queue."""
            while True:
                try:
                    line = await asyncio.wait_for(hook_sse_queue.get(), timeout=0.05)
                    log.info("_hook_sse_pump: got item from hook_sse_queue, forwarding to merge_queue (line_preview=%.80s)", str(line)[:80])
                    await merge_queue.put(("hook_sse", line))
                except asyncio.TimeoutError:
                    continue
                except asyncio.CancelledError:
                    # Drain remaining items
                    while not hook_sse_queue.empty():
                        await merge_queue.put(("hook_sse", hook_sse_queue.get_nowait()))
                    return

        async def _agent_event_pump():
            """Pump agent events into merge queue."""
            async for event in run_agent(
                user_query=user_message,
                flags=flags,
                config=services.config,
                sdk_manager=services.sdk_manager,
                mcp_server=services.mcp_server,
                worktree_root=(
                    str(services.worktree_manager.WORKTREE_ROOT)
                    if services.worktree_manager
                    else None
                ),
                worktree_manager=services.worktree_manager,
                repo_manager=services.repo_manager,
                can_code=True,
                session_store=services.session_store,
                session_id=str(conversation_id),
                conversation_id=conversation_id,
                set_status=None,
                is_web=True,
                file_parts=file_parts or None,
            ):
                await merge_queue.put(("agent_event", event))
            await merge_queue.put(None)  # sentinel: agent done

        try:
            # Create user message + file parts (committed immediately)
            await persister.create_user_message(
                user_message, file_parts=file_parts or None
            )

            # Emit SSE start (include conversation_id for new conversations)
            for line in formatter.format_start(conversation_id=conversation_id):
                yield line

            # Register stream in status registry
            _active_streams[conversation_id] = StreamState(
                stream_id=formatter.stream_id,
            )

            # Launch both pumps
            hook_task = asyncio.create_task(_hook_sse_pump())
            agent_task = asyncio.create_task(_agent_event_pump())

            _HEARTBEAT_INTERVAL = 10  # seconds

            agent_done = False
            try:
                while not agent_done:
                    try:
                        item = await asyncio.wait_for(
                            merge_queue.get(), timeout=_HEARTBEAT_INTERVAL
                        )
                    except asyncio.TimeoutError:
                        yield ": heartbeat\n\n"
                        continue
                    if item is None:
                        # Agent stream finished
                        agent_done = True
                        continue

                    tag, payload = item

                    if tag == "hook_sse":
                        # SSE line from hook — yield directly (already formatted)
                        log.info("merge_loop: yielding hook_sse item (preview=%.80s)", str(payload)[:80])
                        yield payload
                    elif tag == "agent_event":
                        event = payload

                        # Update stream status registry
                        stream_state = _active_streams.get(conversation_id)
                        if stream_state:
                            stream_state.last_seq = formatter.event_seq
                            stream_state.last_event_type = event.type.value if hasattr(event, "type") else ""
                            stream_state.last_event_at = time.monotonic()
                            if isinstance(event, Error) and event.recoverable:
                                stream_state.recoverable_error = True

                        # Waiting events: just emit SSE, don't persist
                        if isinstance(event, Waiting):
                            for line in formatter.format_event(event):
                                yield line
                            continue

                        # Accumulate text for title generation
                        if needs_title and isinstance(event, TextDelta):
                            accumulated_text += event.text

                        # Tool events: emit SSE first, then persist
                        if isinstance(event, (ToolStart, ToolEnd)):
                            if isinstance(event, ToolStart):
                                # Yield SSE immediately — don't wait for DB write
                                for line in formatter.format_event(event):
                                    yield line
                            await persister.handle_event(event)
                            if isinstance(event, ToolEnd):
                                # ToolEnd SSE is still emitted by PostToolUse hook path
                                file_diff = derive_file_diff(event)
                                if file_diff:
                                    await persister.handle_event(file_diff)
                                    for line in formatter.format_event(file_diff):
                                        yield line
                            continue

                        # Persist the event
                        if isinstance(event, Result):
                            await persister.finalize(event)

                            # Flush remaining hook SSE before emitting finish/[DONE]
                            hook_task.cancel()
                            await asyncio.gather(hook_task, return_exceptions=True)
                            while not merge_queue.empty():
                                leftover = merge_queue.get_nowait()
                                if leftover is None:
                                    agent_done = True
                                else:
                                    ltag, lpayload = leftover
                                    if ltag == "hook_sse":
                                        yield lpayload

                            # Fire-and-forget title generation (no longer blocks finish/[DONE])
                            if needs_title and accumulated_text:
                                asyncio.create_task(_generate_title_bg(
                                    title_generator=services.title_generator,
                                    user_message=user_message,
                                    assistant_response=accumulated_text,
                                    conversation_id=conversation_id,
                                    session_factory=session_factory,
                                ))
                        elif isinstance(event, Error):
                            await persister.handle_error(event)
                        else:
                            await persister.handle_event(event)

                        # Format and yield SSE lines for non-tool events
                        for line in formatter.format_event(event):
                            yield line

            finally:
                if not hook_task.done():
                    hook_task.cancel()
                if not agent_task.done():
                    agent_task.cancel()
                await asyncio.gather(hook_task, agent_task, return_exceptions=True)

        except Exception:
            log.exception(
                "chat.stream_error",
                conversation_id=conversation_id,
                user_id=user.id,
            )
            try:
                await persister.handle_error(
                    Error(message="Internal server error during streaming")
                )
            except Exception:
                log.exception("chat.persist_error_failed")

            for line in formatter.format_event(Error(message="Internal server error")):
                yield line
        finally:
            _active_streams.pop(conversation_id, None)
            current_tool_emitter.reset(token)
            current_conversation_id.reset(conv_id_token)
            current_question_emitter.reset(question_emitter_token)
            await persister.flush_uncommitted()
            await persister.close()

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "x-vercel-ai-ui-message-stream": "v1",
        },
    )
