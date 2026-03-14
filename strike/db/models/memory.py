"""Memory model — user-scoped knowledge store with full-text search."""

from __future__ import annotations

from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from strike.db.models.base import Base, SnowflakeIDMixin, TimestampMixin


class Memory(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "memories"

    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=True, index=True
    )  # NULL = global/system memory
    content: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(String(100))
    source: Mapped[str | None] = mapped_column(String(255))
    related_query: Mapped[str | None] = mapped_column(Text)
    access_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    # PostgreSQL full-text search vector (auto-populated by DB trigger)
    search_vector: Mapped[Any] = mapped_column(TSVECTOR, nullable=True)

    # Relationships
    user = relationship("User")

    __table_args__ = (Index("ix_memories_search_vector", "search_vector", postgresql_using="gin"),)
