"""Message endpoints."""

from __future__ import annotations

import json

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from strike.api.deps import get_current_user
from strike.api.schemas import (
    MessageResponse,
    PaginatedResponse,
)
from strike.db.engine import get_session
from strike.db.models.enums import MessageType
from strike.db.models.user import User
from strike.db.repositories.conversation_repo import ConversationRepository
from strike.db.repositories.message_repo import MessageRepository
from strike.lib.uploadcare import generate_signed_url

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
    # After DESC+reverse, the extra row from n+1 is the oldest (first).
    # Drop it to keep only the newest `limit` messages.
    data = messages[-limit:] if has_more else messages

    next_cursor = None
    if has_more and data:
        next_cursor = str(data[0].sequence)

    response_data = []
    for m in data:
        text = m.text
        # Inject signed URLs for file messages
        if m.type == MessageType.FILE and text:
            try:
                file_data = json.loads(text)
                if file_data.get("uploadcare_uuid"):
                    file_data["url"] = generate_signed_url(file_data["uploadcare_uuid"])
                    text = json.dumps(file_data)
            except (json.JSONDecodeError, RuntimeError):
                pass  # If signing fails, serve without URL
        response_data.append(
            MessageResponse(
                id=m.id,
                conversation_id=m.conversation_id,
                user_id=m.user_id,
                sequence=m.sequence,
                role=m.role,
                type=m.type,
                text=text,
                call_id=m.call_id,
                metadata_=m.metadata_,
                created_at=m.created_at,
                updated_at=m.updated_at,
            )
        )

    return PaginatedResponse(
        data=response_data,
        next_cursor=next_cursor,
        has_more=has_more,
    )
