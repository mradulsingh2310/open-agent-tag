"""Queue API — enqueue messages, send-now interrupts, cancel, and fetch queue state."""

from __future__ import annotations

import json
from datetime import datetime

import structlog
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.api.deps import get_current_user
from open_agent_tag.api.schemas import (
    QueuedMessageItem,
    QueueMessageRequest,
    QueueMessageResponse,
)
from open_agent_tag.api.streaming import _sse_line
from open_agent_tag.common.interrupt import interrupt_manager
from open_agent_tag.common.models import QueuedMessage
from open_agent_tag.common.session import get_session_manager
from open_agent_tag.db.engine import get_session
from open_agent_tag.db.models.user import User
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository

log = structlog.get_logger("open_agent_tag.api.queue")

router = APIRouter()


def _nanoid(size: int = 21) -> str:
    """Generate a URL-safe nanoid."""
    import secrets
    import string

    alphabet = string.ascii_letters + string.digits + "-_"
    return "".join(secrets.choice(alphabet) for _ in range(size))


@router.post("/chat/{conversation_id}/queue")
async def queue_message(
    conversation_id: int,
    body: QueueMessageRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> QueueMessageResponse:
    """Queue a message or trigger a send-now interrupt."""
    conv_repo = ConversationRepository(session)
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=403, detail="Access denied")

    sm = get_session_manager()
    session_key = str(conversation_id)

    if not await sm.is_active(session_key):
        return QueueMessageResponse(
            status="no_active_session",
            position=None,
            queued_messages=[],
        )

    if body.action == "queue":
        message_key = _nanoid()
        msg = QueuedMessage(
            text=body.message,
            user_id=str(user.id),
            message_key=message_key,
        )
        position = await sm.enqueue(session_key, msg)

        # Push notification to active SSE stream
        notif_queue = sm.get_notification_queue(session_key)
        await notif_queue.put(
            _sse_line({
                "type": "data-message-queued",
                "data": {
                    "messageKey": message_key,
                    "text": body.message,
                    "position": position,
                },
            })
        )

        # Build current queue state for response
        current_queue = await sm.get_queued(session_key)
        items = [
            QueuedMessageItem(
                message_key=m.message_key,
                text=m.text,
                position=i + 1,
            )
            for i, m in enumerate(current_queue)
        ]

        log.info(
            "queue.enqueued",
            conversation_id=conversation_id,
            message_key=message_key,
            position=position,
        )

        return QueueMessageResponse(
            status="queued",
            position=position,
            queued_messages=items,
        )

    elif body.action == "send_now":
        interrupt_manager.set_interrupt(session_key, body.message)

        # Push notification to active SSE stream
        notif_queue = sm.get_notification_queue(session_key)
        await notif_queue.put(
            _sse_line({
                "type": "data-message-interrupt",
                "data": {"text": body.message},
            })
        )

        log.info(
            "queue.send_now",
            conversation_id=conversation_id,
        )

        return QueueMessageResponse(
            status="interrupted",
            position=None,
            queued_messages=[],
        )

    raise HTTPException(status_code=422, detail=f"Unknown action: {body.action}")


@router.delete("/chat/{conversation_id}/queue/{message_key}")
async def cancel_queued_message(
    conversation_id: int,
    message_key: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Cancel a specific queued message."""
    conv_repo = ConversationRepository(session)
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=403, detail="Access denied")

    sm = get_session_manager()
    session_key = str(conversation_id)
    removed = await sm.remove_queued(session_key, message_key)

    if removed:
        # Push cancellation notification to SSE stream
        notif_queue = sm.get_notification_queue(session_key)
        await notif_queue.put(
            _sse_line({
                "type": "data-message-cancelled",
                "data": {"messageKey": message_key},
            })
        )

    return {"status": "cancelled" if removed else "not_found"}


@router.get("/chat/{conversation_id}/queue")
async def get_queue_state(
    conversation_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Fetch current queue state (useful on reconnect)."""
    conv_repo = ConversationRepository(session)
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=403, detail="Access denied")

    sm = get_session_manager()
    session_key = str(conversation_id)
    current_queue = await sm.get_queued(session_key)

    return {
        "queued_messages": [
            {
                "message_key": m.message_key,
                "text": m.text,
                "position": i + 1,
            }
            for i, m in enumerate(current_queue)
        ],
        "is_active": await sm.is_active(session_key),
    }
