"""Regenerate + branch management endpoints."""

from __future__ import annotations

import asyncio
from typing import AsyncGenerator

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from open_agent_tag.agents.events import Error, Result, TextDelta, ToolEnd, ToolStart
from open_agent_tag.agents.runner import derive_file_diff, run_agent
from open_agent_tag.api.deps import get_current_user, get_session_factory
from open_agent_tag.api.schemas import (
    BranchInfo,
    BranchPointResponse,
    BranchPointsResponse,
    RegenerateRequest,
    SetActiveBranchRequest,
)
from open_agent_tag.api.streaming import AISDKStreamFormatter, MessagePersister, _sse_line
from open_agent_tag.common.context import (
    current_conversation_id,
    current_question_emitter,
    current_user_id,
)
from open_agent_tag.common.flags import MessageFlags
from open_agent_tag.common.sse_emitter import current_tool_emitter
from open_agent_tag.db.engine import get_session
from open_agent_tag.db.models.enums import MessageRole, MessageType
from open_agent_tag.db.models.message import Message
from open_agent_tag.db.models.message_branch import MessageBranch
from open_agent_tag.db.models.user import User
from open_agent_tag.db.repositories.branch_repo import BranchRepository
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.message_repo import MessageRepository

log = structlog.get_logger("open_agent_tag.api.routes.regenerate")

router = APIRouter()

# ── Mode → system instruction mapping ────────────────────────────────────

RETRY_INSTRUCTIONS = {
    "try_again": None,
    "add_details": (
        "Provide a significantly more detailed and comprehensive response "
        "to the user's question."
    ),
    "more_concise": (
        "Provide a much more concise and to-the-point response."
    ),
    "search_web": (
        "You MUST use the WebSearch tool to find current information "
        "before responding."
    ),
}

THINKING_LEVELS = ["off", "low", "medium", "high"]


def _bump_thinking(current_budget: str | None) -> str:
    current = current_budget or "off"
    idx = THINKING_LEVELS.index(current) if current in THINKING_LEVELS else 0
    new_idx = min(idx + 1, len(THINKING_LEVELS) - 1)
    return THINKING_LEVELS[new_idx]


@router.post("/chat/{conversation_id}/regenerate")
async def regenerate(
    conversation_id: int,
    body: RegenerateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    session_factory: async_sessionmaker = Depends(get_session_factory),
):
    """Regenerate an assistant response, creating a new branch."""
    services = request.app.state.services

    # ── Validate target message ──────────────────────────────────────
    conv_repo = ConversationRepository(session)
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    try:
        target_msg_id = int(body.target_message_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Invalid target_message_id")

    target_msg = await session.get(Message, target_msg_id)
    if target_msg is None or target_msg.conversation_id != conversation_id:
        raise HTTPException(status_code=404, detail="Target message not found")
    if target_msg.role != MessageRole.ASSISTANT:
        raise HTTPException(status_code=422, detail="Target must be an assistant message")

    # ── Find branch point: user TEXT message before target ───────────
    target_branch_id = target_msg.branch_id
    user_msg = None

    if target_branch_id is not None:
        # Target is on a branch — first check for user messages on the branch
        stmt = (
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.branch_id == target_branch_id,
                Message.role == MessageRole.USER,
                Message.type == MessageType.TEXT,
                Message.sequence < target_msg.sequence,
            )
            .order_by(Message.sequence.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        user_msg = result.scalar_one_or_none()

        if user_msg is None:
            # No user message on the branch — look up the original user message
            # on the main branch at the branch point that spawned this branch
            branch = await session.get(MessageBranch, target_branch_id)
            if branch:
                stmt = (
                    select(Message)
                    .where(
                        Message.conversation_id == conversation_id,
                        Message.branch_id.is_(None),
                        Message.role == MessageRole.USER,
                        Message.type == MessageType.TEXT,
                        Message.sequence <= branch.branch_point_seq,
                    )
                    .order_by(Message.sequence.desc())
                    .limit(1)
                )
                result = await session.execute(stmt)
                user_msg = result.scalar_one_or_none()
    else:
        # Target is on the main branch
        stmt = (
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.branch_id.is_(None),
                Message.role == MessageRole.USER,
                Message.type == MessageType.TEXT,
                Message.sequence < target_msg.sequence,
            )
            .order_by(Message.sequence.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        user_msg = result.scalar_one_or_none()

    if user_msg is None:
        raise HTTPException(status_code=422, detail="No user message found before target")

    branch_point_seq = user_msg.sequence
    original_query = user_msg.text or ""

    # ── Create branch ────────────────────────────────────────────────
    branch_repo = BranchRepository(session)

    if body.mode == "custom":
        instruction = body.custom_instruction
    elif body.mode == "think_longer":
        instruction = None
    else:
        instruction = RETRY_INSTRUCTIONS.get(body.mode)

    new_branch = await branch_repo.create_branch(
        conversation_id=conversation_id,
        parent_branch_id=target_branch_id,
        branch_point_seq=branch_point_seq,
        retry_mode=body.mode,
        instruction=instruction,
    )

    await branch_repo.set_active_branch(
        conversation_id, branch_point_seq, new_branch.id
    )
    await session.commit()

    total_branches = len(
        await branch_repo.get_branches_at_point(conversation_id, branch_point_seq)
    ) + 1  # +1 for original

    # ── Build flags ──────────────────────────────────────────────────
    thinking = body.thinking if body.thinking is not None else False
    thinking_budget = body.thinking_budget

    if body.mode == "think_longer":
        thinking = True
        thinking_budget = _bump_thinking(thinking_budget)

    flags = MessageFlags(
        plan_mode=False,
        model=body.model,
        thinking=thinking,
        thinking_budget=thinking_budget,
        raw_query=original_query,
    )

    # ── Build query with instruction ─────────────────────────────────
    if instruction:
        composed_query = f"[System instruction: {instruction}]\n\n{original_query}"
    else:
        composed_query = original_query

    # ── Build conversation context from messages up to branch point ──
    msg_repo = MessageRepository(session)
    context_messages = await msg_repo.get_messages_up_to_seq(
        conversation_id, branch_point_seq, branch_id=target_branch_id
    )
    text_msgs = [m for m in context_messages if m.type == MessageType.TEXT and m.text]

    if text_msgs:
        parts = []
        for m in text_msgs:
            r = "User" if m.role == MessageRole.USER else "Assistant"
            parts.append(f"{r}: {m.text}")
        history = "\n\n".join(parts)
        composed_query = (
            f"<conversation_history>\n{history}\n</conversation_history>"
            f"\n\n{composed_query}"
        )

    current_user_id.set(user.id)

    log.info(
        "regenerate.request",
        conversation_id=conversation_id,
        target_message_id=body.target_message_id,
        mode=body.mode,
        branch_id=new_branch.id,
        branch_index=new_branch.branch_index,
    )

    # ── Stream generator (mirrors chat.py pattern) ───────────────────
    async def _stream() -> AsyncGenerator[str, None]:
        session_key = f"{conversation_id}_b_{new_branch.id}"

        formatter = AISDKStreamFormatter()
        persister = MessagePersister(
            session_factory=session_factory,
            conversation_id=conversation_id,
            user_id=user.id,
            branch_id=new_branch.id,
        )

        hook_sse_queue: asyncio.Queue[str] = asyncio.Queue()

        async def _web_tool_emitter(event):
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
            await hook_sse_queue.put(line)

        token = current_tool_emitter.set(_web_tool_emitter)
        conv_id_token = current_conversation_id.set(conversation_id)
        question_emitter_token = current_question_emitter.set(_web_question_emitter)

        merge_queue: asyncio.Queue[tuple[str, object] | None] = asyncio.Queue()

        async def _hook_sse_pump():
            while True:
                try:
                    line = await asyncio.wait_for(hook_sse_queue.get(), timeout=0.05)
                    await merge_queue.put(("hook_sse", line))
                except asyncio.TimeoutError:
                    continue
                except asyncio.CancelledError:
                    while not hook_sse_queue.empty():
                        await merge_queue.put(("hook_sse", hook_sse_queue.get_nowait()))
                    return

        async def _agent_event_pump():
            async for event in run_agent(
                user_query=composed_query,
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
                session_id=session_key,
                conversation_id=conversation_id,
                set_status=None,
                is_web=True,
                is_regenerate=True,
            ):
                await merge_queue.put(("agent_event", event))
            await merge_queue.put(None)

        try:
            for line in formatter.format_start(conversation_id=conversation_id):
                yield line

            yield _sse_line({
                "type": "data-branch-created",
                "data": {
                    "branchId": str(new_branch.id),
                    "branchIndex": new_branch.branch_index,
                    "totalBranches": total_branches,
                    "branchPointSeq": branch_point_seq,
                },
            })

            hook_task = asyncio.create_task(_hook_sse_pump())
            agent_task = asyncio.create_task(_agent_event_pump())

            agent_done = False
            try:
                while not agent_done:
                    item = await merge_queue.get()
                    if item is None:
                        agent_done = True
                        continue

                    tag, payload = item

                    if tag == "hook_sse":
                        yield payload
                    elif tag == "agent_event":
                        event = payload

                        if isinstance(event, (ToolStart, ToolEnd)):
                            await persister.handle_event(event)
                            if isinstance(event, ToolStart):
                                for line in formatter.format_event(event):
                                    yield line
                            if isinstance(event, ToolEnd):
                                file_diff = derive_file_diff(event)
                                if file_diff:
                                    await persister.handle_event(file_diff)
                                    for line in formatter.format_event(file_diff):
                                        yield line
                            continue

                        if isinstance(event, Result):
                            await persister.finalize(event)

                            if event.sdk_session_id:
                                async with session_factory() as bsess:
                                    b_repo = BranchRepository(bsess)
                                    await b_repo.update_sdk_session_id(
                                        new_branch.id, event.sdk_session_id
                                    )
                                    await bsess.commit()

                            hook_task.cancel()
                            await asyncio.gather(hook_task, return_exceptions=True)
                            while not merge_queue.empty():
                                leftover = merge_queue.get_nowait()
                                if leftover is None:
                                    agent_done = True
                                elif leftover[0] == "hook_sse":
                                    yield leftover[1]
                        elif isinstance(event, Error):
                            await persister.handle_error(event)
                        else:
                            await persister.handle_event(event)

                        for line in formatter.format_event(event):
                            yield line

            finally:
                if not hook_task.done():
                    hook_task.cancel()
                if not agent_task.done():
                    agent_task.cancel()
                await asyncio.gather(
                    hook_task, agent_task, return_exceptions=True
                )

        except Exception:
            log.exception(
                "regenerate.stream_error",
                conversation_id=conversation_id,
            )
            try:
                await persister.handle_error(
                    Error(message="Internal server error during streaming")
                )
            except Exception:
                log.exception("regenerate.persist_error_failed")
            for line in formatter.format_event(
                Error(message="Internal server error")
            ):
                yield line
        finally:
            current_tool_emitter.reset(token)
            current_conversation_id.reset(conv_id_token)
            current_question_emitter.reset(question_emitter_token)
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


# ── Branch management endpoints ──────────────────────────────────────────


@router.get(
    "/conversations/{conversation_id}/branches",
    response_model=BranchPointsResponse,
)
async def get_branches(
    conversation_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Return all branch points for a conversation."""
    conv_repo = ConversationRepository(session)
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    branch_repo = BranchRepository(session)
    grouped = await branch_repo.get_all_branch_points(conversation_id)
    active_map = await branch_repo.get_active_branches(conversation_id)

    points = []
    for seq, branches in sorted(grouped.items()):
        branch_infos = [
            BranchInfo(id=None, index=0, retry_mode=None, created_at=None),
        ]
        for b in branches:
            branch_infos.append(
                BranchInfo(
                    id=b.id,
                    index=b.branch_index,
                    retry_mode=b.retry_mode,
                    created_at=b.created_at,
                )
            )
        points.append(
            BranchPointResponse(
                branch_point_seq=seq,
                branches=branch_infos,
                active_branch_id=active_map.get(seq),
            )
        )

    return BranchPointsResponse(branch_points=points)


@router.patch(
    "/conversations/{conversation_id}/branches/active",
    status_code=204,
)
async def set_active_branch(
    conversation_id: int,
    body: SetActiveBranchRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Switch the active branch at a given branch point."""
    conv_repo = ConversationRepository(session)
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    branch_repo = BranchRepository(session)
    await branch_repo.set_active_branch(
        conversation_id, body.branch_point_seq, body.branch_id
    )
    await session.commit()
