"""Pydantic request/response schemas for the Strike API.

Separate from ORM models — these define the API contract.
"""

from __future__ import annotations

import base64
from datetime import datetime
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

from strike.db.models.enums import (
    AccessRole,
    ConversationSource,
    ConversationStatus,
    MessageRole,
    PartType,
)

T = TypeVar("T")


# ── Pagination ────────────────────────────────────────────────────────────────


class PaginatedResponse(BaseModel, Generic[T]):
    """Standard cursor-based paginated response."""

    data: list[T]
    next_cursor: str | None = None
    has_more: bool = False


def encode_cursor(updated_at: datetime, id: int) -> str:
    """Encode a composite cursor as base64(iso_timestamp|snowflake_id)."""
    raw = f"{updated_at.isoformat()}|{id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    """Decode a base64 cursor into (updated_at, id).

    Raises ValueError if the cursor is malformed.
    """
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        parts = raw.split("|", 1)
        if len(parts) != 2:
            raise ValueError("Invalid cursor format")
        updated_at = datetime.fromisoformat(parts[0])
        id_ = int(parts[1])
        return updated_at, id_
    except Exception as exc:
        raise ValueError(f"Invalid cursor: {exc}") from exc


# ── User schemas ──────────────────────────────────────────────────────────────


class UserResponse(BaseModel):
    """Response schema for user info."""

    id: int
    email: str
    display_name: str | None = None
    slack_user_id: str | None = None
    created_at: datetime
    updated_at: datetime


class UserUpdate(BaseModel):
    """Request schema for PATCH /users/me."""

    display_name: str = Field(..., min_length=1, max_length=255)


# ── Conversation schemas ─────────────────────────────────────────────────────


class ConversationCreate(BaseModel):
    """Request schema for POST /conversations."""

    source: ConversationSource = ConversationSource.WEB


class ConversationListItem(BaseModel):
    """Response schema for conversation list items."""

    id: int
    title: str | None = None
    source: ConversationSource
    status: ConversationStatus
    created_at: datetime
    updated_at: datetime


class ConversationResponse(BaseModel):
    """Response schema for a single conversation (without messages)."""

    id: int
    owner_id: int
    title: str | None = None
    source: ConversationSource
    status: ConversationStatus
    slack_channel_id: str | None = None
    slack_thread_ts: str | None = None
    created_at: datetime
    updated_at: datetime


class ConversationDetailResponse(BaseModel):
    """Response schema for GET /conversations/{id} — metadata + messages."""

    id: int
    owner_id: int
    title: str | None = None
    source: ConversationSource
    status: ConversationStatus
    created_at: datetime
    updated_at: datetime
    messages: list[MessageResponse] = []


# ── Message schemas ───────────────────────────────────────────────────────────


class PartResponse(BaseModel):
    """Response schema for a message part."""

    id: int
    sequence: int
    type: PartType
    data: dict[str, Any]
    created_at: datetime


class MessageResponse(BaseModel):
    """Response schema for a message with its parts."""

    id: int
    conversation_id: int
    user_id: int | None = None
    sequence: int
    role: MessageRole
    metadata: dict[str, Any] | None = Field(None, alias="metadata_")
    parts: list[PartResponse] = []
    created_at: datetime
    updated_at: datetime


# ── Chat schemas ──────────────────────────────────────────────────────────────


class ChatRequest(BaseModel):
    """Request schema for POST /chat."""

    message: str = Field(..., min_length=1, max_length=100_000)
    conversation_id: int | None = None  # Omit to create new conversation
    model: str | None = None  # Equivalent to Slack --model
    plan_mode: bool = False  # Equivalent to Slack --plan


# Fix forward reference in ConversationDetailResponse
ConversationDetailResponse.model_rebuild()
