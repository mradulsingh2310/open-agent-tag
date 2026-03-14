"""User model."""

from __future__ import annotations

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from strike.db.models.base import Base, SnowflakeIDMixin, TimestampMixin


class User(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    display_name: Mapped[str | None] = mapped_column(String(255))
    slack_user_id: Mapped[str | None] = mapped_column(String(50), unique=True, index=True)
    jumpcloud_sub: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)

    # Relationships
    conversations = relationship("Conversation", back_populates="owner")
    conversation_access_list = relationship("ConversationAccess", back_populates="user")
