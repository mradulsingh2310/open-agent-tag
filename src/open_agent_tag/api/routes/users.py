"""User endpoints."""

from __future__ import annotations

import os

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.api.deps import get_current_user
from open_agent_tag.api.schemas import UserResponse, UserUpdate
from open_agent_tag.db.engine import get_session
from open_agent_tag.db.models.user import User

log = structlog.get_logger("open_agent_tag.api.routes.users")

router = APIRouter()


def _avatar_url(user: User) -> str | None:
    if not user.avatar_uploadcare_uuid:
        return None
    return f"https://ucarecdn.com/{user.avatar_uploadcare_uuid}/"


def _user_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        slack_user_id=user.slack_user_id,
        avatar_sync_status=user.avatar_sync_status,
        avatar_url=_avatar_url(user),
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


@router.get("/me", response_model=UserResponse)
async def get_me(user: User = Depends(get_current_user)) -> UserResponse:
    """Get the current user's profile.

    Auto-creates the user on first request if they don't exist.
    If display_name is NULL, the frontend should show an onboarding modal.
    """
    return _user_response(user)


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

    return _user_response(user)


@router.post("/me/sync-avatar", response_model=UserResponse)
async def sync_avatar(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> UserResponse:
    """Sync the current user's Slack avatar into Uploadcare."""
    slack_token = os.environ.get("SLACK_BOT_TOKEN")
    uploadcare_public_key = os.environ.get("UPLOADCARE_PUBLIC_KEY")
    uploadcare_secret_key = os.environ.get("UPLOADCARE_SECRET_KEY")

    if not slack_token:
        raise HTTPException(status_code=500, detail="SLACK_BOT_TOKEN is not configured")
    if not uploadcare_public_key or not uploadcare_secret_key:
        raise HTTPException(status_code=500, detail="Uploadcare credentials are not configured")

    headers = {"Authorization": f"Bearer {slack_token}"}

    async with httpx.AsyncClient(timeout=20.0) as client:
        if not user.slack_user_id:
            lookup_resp = await client.get(
                "https://slack.com/api/users.lookupByEmail",
                params={"email": user.email},
                headers=headers,
            )
            lookup_data = lookup_resp.json()
            if not lookup_data.get("ok"):
                user.avatar_sync_status = "not_found"
                user.avatar_uploadcare_uuid = None
                await session.flush()
                return _user_response(user)
            user.slack_user_id = lookup_data.get("user", {}).get("id")

        info_resp = await client.get(
            "https://slack.com/api/users.info",
            params={"user": user.slack_user_id},
            headers=headers,
        )
        info_data = info_resp.json()
        image_url = info_data.get("user", {}).get("profile", {}).get("image_512")
        if not info_data.get("ok") or not image_url:
            user.avatar_sync_status = "not_found"
            user.avatar_uploadcare_uuid = None
            await session.flush()
            return _user_response(user)

        image_resp = await client.get(image_url)
        upload_resp = await client.post(
            "https://upload.uploadcare.com/base/",
            data={
                "UPLOADCARE_PUB_KEY": uploadcare_public_key,
                "UPLOADCARE_STORE": "1",
            },
            files={
                "file": (
                    "avatar",
                    image_resp.content,
                    image_resp.headers.get("content-type", "application/octet-stream"),
                )
            },
            auth=(uploadcare_public_key, uploadcare_secret_key),
        )
        upload_data = upload_resp.json()
        avatar_uuid = upload_data.get("file") or upload_data.get("uuid")
        if not avatar_uuid:
            raise HTTPException(status_code=500, detail="Uploadcare upload failed")

    user.avatar_uploadcare_uuid = avatar_uuid
    user.avatar_sync_status = "synced"
    await session.flush()
    log.info("api.user.avatar_synced", user_id=user.id)
    return _user_response(user)
