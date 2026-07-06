"""User model."""

from __future__ import annotations

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from open_agent_tag.db.models.base import Base, SnowflakeIDMixin, TimestampMixin


class User(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    display_name: Mapped[str | None] = mapped_column(String(255))
    slack_user_id: Mapped[str | None] = mapped_column(String(50), unique=True, index=True)
    jumpcloud_sub: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)
    avatar_uploadcare_uuid: Mapped[str | None] = mapped_column(String(36))
    avatar_sync_status: Mapped[str] = mapped_column(
        String(20),
        default="not_synced",
        server_default="not_synced",
    )

    # Model preferences (persisted for "last used" behavior)
    preferred_model: Mapped[str | None] = mapped_column(String(100))
    preferred_thinking_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    preferred_thinking_budget: Mapped[str] = mapped_column(String(20), default="medium", server_default="medium")

    # Relationships
    conversations = relationship("Conversation", back_populates="owner")
    conversation_access_list = relationship("ConversationAccess", back_populates="user")
