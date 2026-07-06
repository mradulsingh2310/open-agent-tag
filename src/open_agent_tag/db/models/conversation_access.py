"""ConversationAccess join-table model."""

from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import ENUM
from sqlalchemy.orm import Mapped, mapped_column, relationship

from open_agent_tag.db.models.base import Base, SnowflakeIDMixin, TimestampMixin
from open_agent_tag.db.models.enums import AccessRole


class ConversationAccess(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "conversation_access"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[AccessRole] = mapped_column(
        ENUM(
            AccessRole,
            name="accessrole",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        nullable=False,
    )

    # Relationships
    user = relationship("User", back_populates="conversation_access_list")
    conversation = relationship("Conversation", back_populates="access_list")

    __table_args__ = (
        UniqueConstraint("user_id", "conversation_id", name="uq_conversation_access_user_conv"),
    )
