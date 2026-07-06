"""POST /api/v1/chat/{conversation_id}/answer — submit answers to pending questions."""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.api.deps import get_current_user
from open_agent_tag.db.engine import get_session
from open_agent_tag.db.models.user import User
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.handlers.question_registry import QuestionRegistry

log = structlog.get_logger("open_agent_tag.api.questions")

router = APIRouter()


class AnswerRequest(BaseModel):
    answers: dict[str, Any]  # question index -> selected option label or custom text
    skipped: bool = False


@router.post("/chat/{conversation_id}/answer")
async def answer_question(
    conversation_id: int,
    body: AnswerRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Submit answers to a pending ask_user_question tool call."""
    # Verify access
    conv_repo = ConversationRepository(session)
    role = await conv_repo.check_access(conversation_id, user.id)
    if role is None:
        raise HTTPException(status_code=403, detail="Access denied")

    registry = QuestionRegistry.get_instance()
    pq = registry.get(str(conversation_id))
    if pq is None:
        raise HTTPException(status_code=404, detail="No pending question for this conversation")

    if body.skipped:
        pq.skipped = True
    else:
        pq.answers = body.answers

    pq.event.set()

    # Clean up the registry entry since we've handled it
    registry.remove(str(conversation_id))

    log.info(
        "question.answered",
        conversation_id=conversation_id,
        skipped=body.skipped,
        answer_count=len(body.answers),
    )
    return {"status": "ok"}
