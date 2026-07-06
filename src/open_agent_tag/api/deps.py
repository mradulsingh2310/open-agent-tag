"""FastAPI dependencies for the Open Agent Tag API."""

from __future__ import annotations

import structlog
from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from open_agent_tag.db.engine import AsyncSessionFactory, get_session
from open_agent_tag.db.models.user import User
from open_agent_tag.db.repositories.user_repo import UserRepository

log = structlog.get_logger("open_agent_tag.api.deps")


def get_session_factory() -> async_sessionmaker:
    """Dependency that returns the async session factory.

    Overridable in tests to inject a test session factory.
    """
    return AsyncSessionFactory


async def get_current_user(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> User:
    """Resolve the authenticated user from JWT claims.

    JWT claims are set on ``request.state.jwt_claims`` by JWTAuthMiddleware
    before the route handler runs.

    Flow:
    1. Read verified claims from request.state
    2. Look up user by ``jumpcloud_sub`` (stable across email changes)
    3. Not found → auto-create user from claims (JIT provisioning);
       also links to an existing Slack user if email matches
    4. Found → optionally sync ``display_name`` if it changed in JumpCloud
    5. Attach ``groups`` to request.state for downstream authorization
    6. Return User ORM object
    """
    claims = getattr(request.state, "jwt_claims", None)
    if not claims:
        raise HTTPException(status_code=401, detail="Not authenticated")

    sub: str = claims.get("sub", "")
    if not sub:
        raise HTTPException(status_code=401, detail="Token missing 'sub' claim")

    # JumpCloud puts profile claims inside "ext" in the JWT access token
    ext: dict = claims.get("ext", {})
    email: str = ext.get("email", "").strip().lower()
    display_name: str | None = ext.get("name") or ext.get("preferred_username")

    user_repo = UserRepository(session)

    # Primary lookup: stable JumpCloud subject identifier
    user = await user_repo.get_by_jumpcloud_sub(sub)

    if user is None:
        # JIT provisioning — create from JWT claims.
        # create_or_get_by_email also links with an existing Slack user if the
        # email already exists in the DB.
        user, created = await user_repo.create_or_get_by_email(
            email=email,
            display_name=display_name,
            jumpcloud_sub=sub,
        )
        if not created and user.jumpcloud_sub is None:
            # Existing user (came in via Slack) — link jumpcloud_sub now
            user = await user_repo.link_jumpcloud_sub(user.id, sub)
            log.info("api.user.jumpcloud_linked", user_id=user.id, email=email)
        elif created:
            log.info("api.user.jit_created", user_id=user.id, email=email)
    else:
        # Sync display_name if it changed in JumpCloud
        if display_name and user.display_name != display_name:
            user.display_name = display_name
            await session.flush()

    # Store groups on request.state for group-based authorization (coding features).
    # JumpCloud sends userGroup as a string (1 group) or list (multiple groups).
    raw_group = ext.get("userGroup")
    request.state.user_groups = (
        raw_group if isinstance(raw_group, list)
        else [raw_group] if isinstance(raw_group, str)
        else []
    )

    return user
