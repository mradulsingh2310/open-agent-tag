"""Message model."""

from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey, Index, Integer
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from strike.db.models.base import Base, SnowflakeIDMixin, TimestampMixin
from strike.db.models.enums import MessageRole


class Message(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "messages"

    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=True
    )  # NULL for assistant messages
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[MessageRole] = mapped_column(
        ENUM(
            MessageRole,
            name="messagerole",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        nullable=False,
    )
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSONB)

    # Relationships
    conversation = relationship("Conversation", back_populates="messages")
    user = relationship("User")
    parts = relationship(
        "Part",
        back_populates="message",
        cascade="all, delete-orphan",
        order_by="Part.sequence",
    )

    __table_args__ = (Index("ix_messages_conversation_sequence", "conversation_id", "sequence"),)
