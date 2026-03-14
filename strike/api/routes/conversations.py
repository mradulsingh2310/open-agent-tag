"""Conversation endpoints."""

from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from strike.api.deps import get_current_user
from strike.api.schemas import (
    ConversationCreate,
    ConversationDetailResponse,
    ConversationListItem,
    ConversationResponse,
    MessageResponse,
    PaginatedResponse,
    PartResponse,
    decode_cursor,
    encode_cursor,
)
from strike.db.engine import get_session
from strike.db.models.enums import AccessRole
from strike.db.models.user import User
from strike.db.repositories.conversation_repo import ConversationRepository
from strike.db.repositories.message_repo import MessageRepository

log = structlog.get_logger("strike.api.routes.conversations")

router = APIRouter()

_DEFAULT_PAGE_SIZE = 50
_DETAIL_MESSAGE_LIMIT = 50


@router.get("", response_model=PaginatedResponse[ConversationListItem])
async def list_conversations(
    cursor: str | None = Query(None, description="Pagination cursor from previous response"),
    limit: int = Query(_DEFAULT_PAGE_SIZE, ge=1, le=100),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> PaginatedResponse[ConversationListItem]:
    """List conversations the current user has access to.

    Cursor-based pagination ordered by updated_at DESC.
    """
    cursor_updated_at = None
    cursor_id = None
    if cursor:
        try:
            cursor_updated_at, cursor_id = decode_cursor(cursor)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid cursor")

    repo = ConversationRepository(session)

    # n+1 trick: fetch one extra to determine has_more
    rows = await repo.list_for_user(
        user_id=user.id,
        limit=limit + 1,
        cursor_updated_at=cursor_updated_at,
        cursor_id=cursor_id,
    )

    has_more = len(rows) > limit
    data = rows[:limit]

    next_cursor = None
    if has_more and data:
        last = data[-1]
        next_cursor = encode_cursor(last.updated_at, last.id)

    return PaginatedResponse(
        data=[
            ConversationListItem(
                id=c.id,
                title=c.title,
                source=c.source,
                status=c.status,
                created_at=c.created_at,
                updated_at=c.updated_at,
            )
            for c in data
        ],
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.post("", response_model=ConversationResponse, status_code=201)
async def create_conversation(
    body: ConversationCreate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> ConversationResponse:
    """Create a new conversation."""
    repo = ConversationRepository(session)
    conv = await repo.create(
        owner_id=user.id,
        source=body.source,
    )

    log.info(
        "api.conversation.created", conversation_id=conv.id, user_id=user.id, source=body.source
    )

    return ConversationResponse(
        id=conv.id,
        owner_id=conv.owner_id,
        title=conv.title,
        source=conv.source,
        status=conv.status,
        slack_channel_id=conv.slack_channel_id,
        slack_thread_ts=conv.slack_thread_ts,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


@router.get("/{conversation_id}", response_model=ConversationDetailResponse)
async def get_conversation(
    conversation_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> ConversationDetailResponse:
    """Get conversation detail with first 50 messages and their parts."""
    conv_repo = ConversationRepository(session)

    # Check access
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    conv = await conv_repo.get_by_id(conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    # Fetch first 50 messages with parts
    msg_repo = MessageRepository(session)
    messages = await msg_repo.get_conversation_history(
        conversation_id=conversation_id,
        limit=_DETAIL_MESSAGE_LIMIT,
    )

    return ConversationDetailResponse(
        id=conv.id,
        owner_id=conv.owner_id,
        title=conv.title,
        source=conv.source,
        status=conv.status,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[
            MessageResponse(
                id=m.id,
                conversation_id=m.conversation_id,
                user_id=m.user_id,
                sequence=m.sequence,
                role=m.role,
                metadata_=m.metadata_,
                parts=[
                    PartResponse(
                        id=p.id,
                        sequence=p.sequence,
                        type=p.type,
                        data=p.data,
                        created_at=p.created_at,
                    )
                    for p in m.parts
                ],
                created_at=m.created_at,
                updated_at=m.updated_at,
            )
            for m in messages
        ],
    )


@router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Delete a conversation. Only the owner can delete."""
    conv_repo = ConversationRepository(session)

    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if role != AccessRole.OWNER:
        raise HTTPException(status_code=403, detail="Only the conversation owner can delete")

    await conv_repo.delete(conversation_id)
    log.info("api.conversation.deleted", conversation_id=conversation_id, user_id=user.id)
