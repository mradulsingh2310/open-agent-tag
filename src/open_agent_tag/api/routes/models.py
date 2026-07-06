"""GET /api/v1/models — returns available models grouped by provider."""

from __future__ import annotations

from collections import defaultdict

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.api.deps import get_current_user, get_session
from open_agent_tag.common.llm_settings import AVAILABLE_MODELS, DEFAULT_WEB_MODEL
from open_agent_tag.db.models.user import User

router = APIRouter()


@router.get("/models")
async def list_models(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Return available models grouped by provider, with user preferences."""
    groups_dict: dict[str, list[dict]] = defaultdict(list)
    for m in AVAILABLE_MODELS:
        groups_dict[m.provider].append({
            "id": m.id,
            "name": m.name,
            "provider": m.provider,
            "description": m.description,
            "supports_thinking": m.supports_thinking,
            "max_tokens": m.max_tokens,
            "is_default": m.is_default,
        })

    groups = [
        {"provider": provider, "models": models}
        for provider, models in groups_dict.items()
    ]

    return {
        "groups": groups,
        "default_model": DEFAULT_WEB_MODEL,
        "user_preferred_model": user.preferred_model,
        "user_preferred_thinking_enabled": user.preferred_thinking_enabled,
        "user_preferred_thinking_budget": user.preferred_thinking_budget,
    }


class PreferenceUpdate(BaseModel):
    preferred_model: str | None = None
    preferred_thinking_enabled: bool | None = None
    preferred_thinking_budget: str | None = None


@router.patch("/models/preferences")
async def update_model_preferences(
    body: PreferenceUpdate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """Update the user's model preferences (last-used model, thinking config)."""
    if body.preferred_model is not None:
        user.preferred_model = body.preferred_model
    if body.preferred_thinking_enabled is not None:
        user.preferred_thinking_enabled = body.preferred_thinking_enabled
    if body.preferred_thinking_budget is not None:
        user.preferred_thinking_budget = body.preferred_thinking_budget

    session.add(user)
    await session.commit()
    await session.refresh(user)

    return {
        "preferred_model": user.preferred_model,
        "preferred_thinking_enabled": user.preferred_thinking_enabled,
        "preferred_thinking_budget": user.preferred_thinking_budget,
    }
