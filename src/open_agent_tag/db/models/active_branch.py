"""ConversationActiveBranch model — tracks which branch is active at each branch point."""

from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from open_agent_tag.db.models.base import Base, SnowflakeIDMixin


class ConversationActiveBranch(Base, SnowflakeIDMixin):
    __tablename__ = "conversation_active_branches"

    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    branch_point_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    active_branch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("message_branches.id", ondelete="SET NULL"), nullable=True
    )

    # Relationships
    conversation = relationship("Conversation")
    active_branch = relationship("MessageBranch")
