"""User endpoints."""

from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from strike.api.deps import get_current_user
from strike.api.schemas import UserResponse, UserUpdate
from strike.db.engine import get_session
from strike.db.models.user import User

log = structlog.get_logger("strike.api.routes.users")

router = APIRouter()


@router.get("/me", response_model=UserResponse)
async def get_me(user: User = Depends(get_current_user)) -> UserResponse:
    """Get the current user's profile.

    Auto-creates the user on first request if they don't exist.
    If display_name is NULL, the frontend should show an onboarding modal.
    """
    return UserResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        slack_user_id=user.slack_user_id,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


@router.patch("/me", response_model=UserResponse)
async def update_me(
    body: UserUpdate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> UserResponse:
    """Update the current user's profile (e.g. set display_name during onboarding)."""
    user.display_name = body.display_name
    await session.flush()

    log.info("api.user.updated", user_id=user.id, display_name=body.display_name)

    return UserResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        slack_user_id=user.slack_user_id,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )
