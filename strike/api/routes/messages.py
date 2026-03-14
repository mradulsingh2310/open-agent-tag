"""Message endpoints."""

from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from strike.api.deps import get_current_user
from strike.api.schemas import (
    MessageResponse,
    PaginatedResponse,
    PartResponse,
)
from strike.db.engine import get_session
from strike.db.models.user import User
from strike.db.repositories.conversation_repo import ConversationRepository
from strike.db.repositories.message_repo import MessageRepository

log = structlog.get_logger("strike.api.routes.messages")

router = APIRouter()

_DEFAULT_PAGE_SIZE = 50


@router.get(
    "/{conversation_id}/messages",
    response_model=PaginatedResponse[MessageResponse],
)
async def list_messages(
    conversation_id: int,
    before_sequence: int | None = Query(
        None, description="Fetch messages before this sequence number"
    ),
    limit: int = Query(_DEFAULT_PAGE_SIZE, ge=1, le=100),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> PaginatedResponse[MessageResponse]:
    """List messages in a conversation with cursor-based pagination.

    Uses before_sequence for cursor-based pagination (sequence-based).
    Messages are returned in ascending sequence order.
    """
    conv_repo = ConversationRepository(session)

    # Check access
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    msg_repo = MessageRepository(session)

    # n+1 trick
    messages = await msg_repo.get_conversation_history(
        conversation_id=conversation_id,
        limit=limit + 1,
        before_sequence=before_sequence,
    )

    has_more = len(messages) > limit
    data = messages[:limit]

    # For messages, the cursor is the first message's sequence (since they're ASC ordered
    # and we paginate backwards with before_sequence)
    next_cursor = None
    if has_more and data:
        # The next page should fetch messages before the first message's sequence
        # (since messages are ordered ASC, the "older" messages have lower sequences)
        next_cursor = str(data[0].sequence)

    return PaginatedResponse(
        data=[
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
            for m in data
        ],
        next_cursor=next_cursor,
        has_more=has_more,
    )
