"""Message model — each row is a single content block (text, tool, diff, etc.)."""

from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from open_agent_tag.db.models.base import Base, SnowflakeIDMixin, TimestampMixin
from open_agent_tag.db.models.enums import MessageRole, MessageType


class Message(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "messages"

    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=False
    )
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
    type: Mapped[MessageType] = mapped_column(
        ENUM(
            MessageType,
            name="messagetype",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        nullable=False,
    )
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    call_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSONB)
    branch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("message_branches.id", ondelete="CASCADE"), nullable=True
    )

    # Relationships
    conversation = relationship("Conversation", back_populates="messages")
    user = relationship("User")
    branch = relationship("MessageBranch", back_populates="messages")

    __table_args__ = (
        Index("ix_messages_conversation_sequence", "conversation_id", "sequence"),
        Index("ix_messages_conversation_type", "conversation_id", "type"),
        Index(
            "ix_messages_call_id",
            "call_id",
            postgresql_where=call_id.isnot(None),
        ),
        Index("ix_messages_conv_branch_seq", "conversation_id", "branch_id", "sequence"),
    )
