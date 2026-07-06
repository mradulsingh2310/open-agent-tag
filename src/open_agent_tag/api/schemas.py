"""Pydantic request/response schemas for the Open Agent Tag API.

Separate from ORM models — these define the API contract.
"""

from __future__ import annotations

import base64
from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, field_serializer

from open_agent_tag.db.models.enums import (
    AccessRole,
    ConversationSource,
    ConversationStatus,
    MessageRole,
    MessageType,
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
    avatar_sync_status: str = "not_synced"
    avatar_url: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_serializer("id")
    @classmethod
    def serialize_id(cls, v: int) -> str:
        return str(v)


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

    @field_serializer("id")
    @classmethod
    def serialize_id(cls, v: int) -> str:
        return str(v)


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

    @field_serializer("id", "owner_id")
    @classmethod
    def serialize_ids(cls, v: int) -> str:
        return str(v)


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

    @field_serializer("id", "owner_id")
    @classmethod
    def serialize_ids(cls, v: int) -> str:
        return str(v)


# ── Message schemas ───────────────────────────────────────────────────────────


class MessageResponse(BaseModel):
    """Response schema for a flat message row."""

    id: int
    conversation_id: int
    user_id: int
    sequence: int
    role: MessageRole
    type: MessageType
    text: str | None = None
    call_id: str | None = None
    metadata: dict[str, Any] | None = Field(None, alias="metadata_")
    branch_id: int | None = None
    created_at: datetime
    updated_at: datetime

    @field_serializer("id", "conversation_id")
    @classmethod
    def serialize_ids(cls, v: int) -> str:
        return str(v)

    @field_serializer("user_id")
    @classmethod
    def serialize_user_id(cls, v: int) -> str:
        return str(v)

    @field_serializer("branch_id")
    @classmethod
    def serialize_branch_id(cls, v: int | None) -> str | None:
        return str(v) if v is not None else None


# ── Chat schemas ──────────────────────────────────────────────────────────────


class UIMessagePart(BaseModel):
    """A single part of a UI message (AI SDK format)."""

    type: str
    text: str | None = None
    # File part fields (present when type="file")
    mediaType: str | None = None
    filename: str | None = None
    uploadcareUuid: str | None = None  # camelCase from JS
    size: int | None = None


class UIMessage(BaseModel):
    """A UI message from the AI SDK DefaultChatTransport."""

    id: str | None = None
    role: str
    parts: list[UIMessagePart] = []
    # Fallback: some transports send content instead of parts
    content: str | None = None


class ChatRequest(BaseModel):
    """Request schema for POST /chat.

    Accepts two formats:
    1. Simple: ``{ message: "text", conversation_id: 123 }``
    2. AI SDK: ``{ messages: [...UIMessage], conversationId: "123" }``

    The AI SDK format comes from ``DefaultChatTransport`` in ``@ai-sdk/react``.
    """

    # ── Simple format (original) ──────────────────────────────────────
    message: str | None = Field(None, max_length=100_000)
    conversation_id: int | None = None

    # ── AI SDK format (from DefaultChatTransport) ─────────────────────
    messages: list[UIMessage] | None = None
    conversationId: str | None = None  # camelCase from JS

    # ── Shared fields ─────────────────────────────────────────────────
    model: str | None = None  # Equivalent to Slack --model
    plan_mode: bool = False  # Equivalent to Slack --plan
    approve_plan: bool = False  # True when transitioning plan → implementation
    plan_text: str | None = None  # The plan text to save to disk on approval
    thinking: bool | None = None  # Enable extended thinking
    thinking_budget: str | None = None  # "low" | "medium" | "high"
    branch_id: int | None = None  # Continue from a specific branch

    def resolve_message_text(self) -> str:
        """Extract the user message text from either format.

        Raises ValueError if no message text can be extracted.
        """
        # Simple format takes priority
        if self.message:
            return self.message

        # AI SDK format: extract text from last user message's parts
        if self.messages:
            # Find the last user message
            for msg in reversed(self.messages):
                if msg.role == "user":
                    # Check parts first
                    for part in msg.parts:
                        if part.type == "text" and part.text:
                            return part.text
                    # Fallback to content field
                    if msg.content:
                        return msg.content
            # If no user message found, try last message regardless of role
            last = self.messages[-1]
            for part in last.parts:
                if part.type == "text" and part.text:
                    return part.text
            if last.content:
                return last.content

        raise ValueError("No message text found in request")

    def resolve_file_parts(self) -> list[dict]:
        """Extract file parts from the last user message."""
        if not self.messages:
            return []
        for msg in reversed(self.messages):
            if msg.role == "user":
                return [
                    {
                        "filename": p.filename,
                        "mime": p.mediaType,
                        "uploadcare_uuid": p.uploadcareUuid,
                        "size": p.size,
                    }
                    for p in msg.parts
                    if p.type == "file" and p.uploadcareUuid
                ]
        return []

    def resolve_conversation_id(self) -> int | None:
        """Resolve conversation ID from either format."""
        if self.conversation_id is not None:
            return self.conversation_id
        if self.conversationId is not None:
            try:
                return int(self.conversationId)
            except (ValueError, TypeError):
                return None
        return None


# ── Regenerate schemas ─────────────────────────────────────────────────


class RegenerateRequest(BaseModel):
    """Request schema for POST /chat/{conversation_id}/regenerate."""

    target_message_id: str
    mode: Literal[
        "try_again", "add_details", "more_concise",
        "think_longer", "search_web", "custom",
    ]
    custom_instruction: str | None = None
    model: str | None = None
    thinking: bool | None = None
    thinking_budget: str | None = None


# ── Branch schemas ────────────────────────────────────────────────────


class BranchInfo(BaseModel):
    id: int | None = None
    index: int
    retry_mode: str | None = None
    created_at: datetime | None = None

    @field_serializer("id")
    @classmethod
    def serialize_id(cls, v: int | None) -> str | None:
        return str(v) if v is not None else None


class BranchPointResponse(BaseModel):
    branch_point_seq: int
    branches: list[BranchInfo]
    active_branch_id: int | None = None

    @field_serializer("active_branch_id")
    @classmethod
    def serialize_active_branch_id(cls, v: int | None) -> str | None:
        return str(v) if v is not None else None


class BranchPointsResponse(BaseModel):
    branch_points: list[BranchPointResponse]


class SetActiveBranchRequest(BaseModel):
    branch_point_seq: int
    branch_id: int | None = None


# Fix forward reference in ConversationDetailResponse
ConversationDetailResponse.model_rebuild()
