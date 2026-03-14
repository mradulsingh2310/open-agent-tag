"""FastAPI dependencies for the Strike API."""

from __future__ import annotations

import structlog
from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strike.db.engine import AsyncSessionFactory, get_session
from strike.db.models.user import User
from strike.db.repositories.user_repo import UserRepository

log = structlog.get_logger("strike.api.deps")


def get_session_factory() -> async_sessionmaker:
    """Dependency that returns the async session factory.

    Overridable in tests to inject a test session factory.
    """
    return AsyncSessionFactory


async def get_current_user(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> User:
    """Authenticate the current user via X-User-Email header.

    Auto-creates the user on first request (display_name stays NULL).
    Uses the same session as the endpoint — flush() only, no commit.
    The auto-commit in get_session handles persistence.
    """
    email = request.headers.get("X-User-Email")
    if not email:
        raise HTTPException(
            status_code=401,
            detail="X-User-Email header is required",
        )

    email = email.strip().lower()
    if not email:
        raise HTTPException(
            status_code=401,
            detail="X-User-Email header must not be empty",
        )

    user_repo = UserRepository(session)
    user, created = await user_repo.create_or_get_by_email(email)

    if created:
        log.info("api.user.auto_created", email=email, user_id=user.id)

    return user
