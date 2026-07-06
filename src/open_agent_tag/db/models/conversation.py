"""Conversation model."""

from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey, String
from sqlalchemy.dialects.postgresql import ENUM
from sqlalchemy.orm import Mapped, mapped_column, relationship

from open_agent_tag.db.models.base import Base, SnowflakeIDMixin, TimestampMixin
from open_agent_tag.db.models.enums import ConversationSource, ConversationStatus


class Conversation(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "conversations"

    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=False, index=True
    )
    title: Mapped[str | None] = mapped_column(String(500))
    source: Mapped[ConversationSource] = mapped_column(
        ENUM(
            ConversationSource,
            name="conversationsource",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        nullable=False,
    )
    status: Mapped[ConversationStatus] = mapped_column(
        ENUM(
            ConversationStatus,
            name="conversationstatus",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        default=ConversationStatus.ACTIVE,
        server_default=ConversationStatus.ACTIVE.value,
        nullable=False,
    )
    slack_channel_id: Mapped[str | None] = mapped_column(String(50), index=True)
    slack_thread_ts: Mapped[str | None] = mapped_column(String(50))

    # Relationships
    owner = relationship("User", back_populates="conversations")
    messages = relationship("Message", back_populates="conversation", cascade="all, delete-orphan")
    session_data = relationship(
        "SessionData",
        back_populates="conversation",
        uselist=False,
        cascade="all, delete-orphan",
    )
    access_list = relationship(
        "ConversationAccess", back_populates="conversation", cascade="all, delete-orphan"
    )
