"""Group-based authorization dependencies for coding features."""

from __future__ import annotations

import structlog
from fastapi import Depends, HTTPException, Request

from open_agent_tag.api.deps import get_current_user
from open_agent_tag.common.config.settings import open_agent_tag_settings
from open_agent_tag.db.models.user import User

log = structlog.get_logger("open_agent_tag.api.auth.permissions")


async def require_engineering(
    request: Request,
    user: User = Depends(get_current_user),
) -> User:
    """FastAPI dependency that restricts access to the engineering JumpCloud group.

    Use this on routes that gate coding features:
    worktree management, code execution, feature implementation, etc.

    The engineering group name is read from the ``JUMPCLOUD_ENGINEERING_GROUP``
    env var.  If the var is empty, the gate is effectively disabled (any
    authenticated user passes) — useful when the group hasn't been configured yet.

    Usage::

        @router.post("/worktrees/{id}/approve")
        async def approve(user: User = Depends(require_engineering)):
            ...
    """
    engineering_group = open_agent_tag_settings.jumpcloud_engineering_group

    # Gate is disabled when the group name hasn't been configured
    if not engineering_group:
        log.debug("auth.engineering_gate_disabled")
        return user

    groups: list[str] = getattr(request.state, "user_groups", [])

    if engineering_group not in groups:
        log.warning(
            "auth.engineering_gate_denied",
            user_id=user.id,
            required_group=engineering_group,
            user_groups=groups,
        )
        raise HTTPException(
            status_code=403,
            detail="Coding features require engineering team membership",
        )

    return user
