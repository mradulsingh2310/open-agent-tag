"""SessionData model — Claude SDK session metadata, 1:1 with conversation.

Stores the sdk_session_id needed to resume Claude CLI sessions, plus
metadata like worktree path, model override, and plan mode state.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from open_agent_tag.db.models.base import Base, SnowflakeIDMixin, TimestampMixin


class SessionData(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "session_data"

    conversation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    sdk_session_id: Mapped[str] = mapped_column(String(255), nullable=False)
    thread_ts: Mapped[str | None] = mapped_column(String(50), nullable=True, unique=True)
    worktree_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    plan_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    can_code: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Relationships
    conversation = relationship("Conversation", back_populates="session_data")
