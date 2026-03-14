"""Part model — fine-grained content blocks within a message."""

from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey, Index, Integer
from sqlalchemy.dialects.postgresql import ENUM, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from strike.db.models.base import Base, SnowflakeIDMixin, TimestampMixin
from strike.db.models.enums import PartType


class Part(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "parts"

    message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[PartType] = mapped_column(
        ENUM(
            PartType,
            name="parttype",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        nullable=False,
    )
    data: Mapped[dict] = mapped_column(JSONB, nullable=False)

    # Relationships
    message = relationship("Message", back_populates="parts")

    __table_args__ = (
        Index("ix_parts_message_sequence", "message_id", "sequence"),
        Index("ix_parts_conversation_type", "conversation_id", "type"),
    )
