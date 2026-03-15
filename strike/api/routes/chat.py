"""POST /api/v1/chat — SSE streaming chat endpoint."""

from __future__ import annotations

from typing import AsyncGenerator

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strike.agents.events import Error, Result, TextDelta, ToolEnd
from strike.agents.runner import derive_file_diff, run_agent
from strike.api.deps import get_current_user, get_session_factory
from strike.api.schemas import ChatRequest
from strike.api.streaming import AISDKStreamFormatter, MessagePersister
from strike.common.context import current_user_id
from strike.common.flags import MessageFlags
from strike.db.engine import get_session
from strike.db.models.enums import ConversationSource, ConversationStatus
from strike.db.models.user import User
from strike.db.repositories.conversation_repo import ConversationRepository

log = structlog.get_logger("strike.api.chat")

router = APIRouter()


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
        raw_query=user_message,
    )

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

        try:
            # Create user message (committed immediately)
            await persister.create_user_message(user_message)

            # Create assistant message row (flushed, not committed)
            await persister.create_assistant_message()

            # Emit SSE start (include conversation_id for new conversations)
            for line in formatter.format_start(conversation_id=conversation_id):
                yield line

            # Run the agent and stream events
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
            ):
                # Accumulate text for title generation
                if needs_title and isinstance(event, TextDelta):
                    accumulated_text += event.text

                # Persist the event
                if isinstance(event, Result):
                    await persister.finalize(event)

                    # Generate title before emitting finish/[DONE]
                    if needs_title and accumulated_text:
                        try:
                            title = await services.title_generator.generate(
                                user_message=user_message,
                                assistant_response=accumulated_text,
                            )
                            # Update title in DB
                            async with session_factory() as title_session:
                                title_repo = ConversationRepository(title_session)
                                await title_repo.update_title(conversation_id, title)
                                await title_session.commit()

                            # Emit title SSE event before finish
                            for line in formatter.format_title_update(title):
                                yield line

                            log.info(
                                "chat.title_generated",
                                conversation_id=conversation_id,
                                title=title,
                            )
                        except Exception:
                            log.exception(
                                "chat.title_generation_failed",
                                conversation_id=conversation_id,
                            )
                            # Title failure is non-fatal — continue to finish

                elif isinstance(event, Error):
                    await persister.handle_error(event)
                else:
                    await persister.handle_event(event)

                # Format and yield SSE lines
                for line in formatter.format_event(event):
                    yield line

                # Derive FileDiff from file-modifying ToolEnd events
                if isinstance(event, ToolEnd):
                    file_diff = derive_file_diff(event)
                    if file_diff:
                        await persister.handle_event(file_diff)
                        for line in formatter.format_event(file_diff):
                            yield line

        except Exception:
            log.exception(
                "chat.stream_error",
                conversation_id=conversation_id,
                user_id=user.id,
            )
            # Try to persist what we have
            try:
                await persister.handle_error(
                    Error(message="Internal server error during streaming")
                )
            except Exception:
                log.exception("chat.persist_error_failed")

            # Send error SSE
            for line in formatter.format_event(Error(message="Internal server error")):
                yield line
        finally:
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
