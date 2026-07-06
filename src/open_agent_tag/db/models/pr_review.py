"""PR Review models — tracks PRs, review iterations, user views, and fix requests."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ENUM
from sqlalchemy.orm import Mapped, mapped_column, relationship

from open_agent_tag.db.models.base import Base, SnowflakeIDMixin, TimestampMixin
from open_agent_tag.db.models.enums import (
    PRFixRequestStatus,
    PRReviewIterationSource,
    PRReviewIterationStatus,
    PRReviewStatus,
)


class PrReview(Base, SnowflakeIDMixin, TimestampMixin):
    """One row per PR tracked in Open Agent Tag."""

    __tablename__ = "pr_reviews"

    repo_name: Mapped[str] = mapped_column(String(255), nullable=False)
    github_owner: Mapped[str] = mapped_column(String(255), nullable=False)
    github_repo: Mapped[str] = mapped_column(String(255), nullable=False)
    pr_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        ENUM(
            PRReviewStatus,
            name="prreviewstatus",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        default=PRReviewStatus.OPEN,
        server_default=PRReviewStatus.OPEN.value,
        nullable=False,
    )
    author_login: Mapped[str | None] = mapped_column(String(255), index=True)
    head_branch: Mapped[str | None] = mapped_column(String(255))
    base_branch: Mapped[str | None] = mapped_column(String(255))
    head_sha: Mapped[str | None] = mapped_column(String(40))
    github_url: Mapped[str | None] = mapped_column(Text)

    # Relationships
    iterations = relationship("PrReviewIteration", back_populates="pr_review", cascade="all, delete-orphan")
    user_views = relationship("PrUserView", back_populates="pr_review", cascade="all, delete-orphan")
    fix_requests = relationship("PrFixRequest", back_populates="pr_review", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("repo_name", "pr_number", name="uq_pr_reviews_repo_pr"),
        {"schema": Base.metadata.schema},
    )


class PrReviewIteration(Base, SnowflakeIDMixin, TimestampMixin):
    """Each review run (from any source)."""

    __tablename__ = "pr_review_iterations"

    pr_review_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("pr_reviews.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(
        ENUM(
            PRReviewIterationSource,
            name="prreviewiterationsource",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        nullable=False,
    )
    triggered_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    head_sha: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(
        ENUM(
            PRReviewIterationStatus,
            name="prreviewiterationstatus",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        default=PRReviewIterationStatus.PENDING,
        server_default=PRReviewIterationStatus.PENDING.value,
        nullable=False,
    )
    summary: Mapped[str | None] = mapped_column(Text)
    comment_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd: Mapped[float | None] = mapped_column(Float)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Relationships
    pr_review = relationship("PrReview", back_populates="iterations")
    conversation = relationship("Conversation")
    triggered_by = relationship("User")


class PrUserView(Base, SnowflakeIDMixin):
    """Tracks 'Recently viewed' for sidebar."""

    __tablename__ = "pr_user_views"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    pr_review_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("pr_reviews.id", ondelete="CASCADE"), nullable=False
    )
    last_viewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    pr_review = relationship("PrReview", back_populates="user_views")
    user = relationship("User")

    __table_args__ = (
        UniqueConstraint("user_id", "pr_review_id", name="uq_pr_user_views_user_pr"),
        {"schema": Base.metadata.schema},
    )


class PrFixRequest(Base, SnowflakeIDMixin, TimestampMixin):
    """Tracks 'Fix with Open Agent Tag' operations."""

    __tablename__ = "pr_fix_requests"

    pr_review_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("pr_reviews.id", ondelete="CASCADE"), nullable=False
    )
    iteration_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("pr_review_iterations.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    github_comment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    steering_input: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        ENUM(
            PRFixRequestStatus,
            name="prfixrequeststatus",
            schema=Base.metadata.schema,
            create_type=False,
            values_callable=lambda e: [x.value for x in e],
        ),
        default=PRFixRequestStatus.PENDING,
        server_default=PRFixRequestStatus.PENDING.value,
        nullable=False,
    )
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    triggered_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id")
    )

    # Relationships
    pr_review = relationship("PrReview", back_populates="fix_requests")
    iteration = relationship("PrReviewIteration")
    conversation = relationship("Conversation")
