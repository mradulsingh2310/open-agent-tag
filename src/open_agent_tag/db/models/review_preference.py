"""Review preference model — per-repo team preferences learned from PR review feedback."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from open_agent_tag.db.models.base import Base, SnowflakeIDMixin, TimestampMixin


class ReviewPreference(Base, SnowflakeIDMixin, TimestampMixin):
    __tablename__ = "review_preferences"

    repo: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    pattern: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # "ignore" | "always_flag" | "convention"
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    source_author: Mapped[str] = mapped_column(String(100), nullable=False)
    source_pr: Mapped[int] = mapped_column(Integer, nullable=False)
    source_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="active"
    )  # "active" | "disputed" | "stale"
    disputed_by: Mapped[str | None] = mapped_column(String(100))
    disputed_reason: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("ix_review_preferences_repo_status", "repo", "status"),
    )
