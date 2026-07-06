"""MessageBranch model — represents a regeneration branch at a specific point."""

from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from open_agent_tag.db.models.base import Base, SnowflakeIDMixin, TimestampMixin


class MessageBranch(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "message_branches"

    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    parent_branch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("message_branches.id", ondelete="SET NULL"), nullable=True
    )
    branch_point_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    branch_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    sdk_session_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    retry_mode: Mapped[str | None] = mapped_column(String(50), nullable=True)
    retry_instruction: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Relationships
    conversation = relationship("Conversation")
    messages = relationship("Message", back_populates="branch", cascade="all, delete-orphan")
