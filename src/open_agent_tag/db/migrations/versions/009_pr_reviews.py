"""Add PR review tables and enums.

Revision ID: 009
Revises: 008
Create Date: 2026-03-18
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ENUM

revision: str = "009"
down_revision: Union[str, None] = "008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    # ── Create new enum types ──────────────────────────────────────────
    op.execute(f"""
        DO $$ BEGIN
            CREATE TYPE {SCHEMA}.prreviewstatus AS ENUM ('open', 'closed', 'merged', 'draft');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$;
    """)
    op.execute(f"""
        DO $$ BEGIN
            CREATE TYPE {SCHEMA}.prreviewiterationsource AS ENUM ('web', 'slack', 'webhook', 'chat');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$;
    """)
    op.execute(f"""
        DO $$ BEGIN
            CREATE TYPE {SCHEMA}.prreviewiterationstatus AS ENUM ('pending', 'running', 'completed', 'failed');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$;
    """)
    op.execute(f"""
        DO $$ BEGIN
            CREATE TYPE {SCHEMA}.prfixrequeststatus AS ENUM ('pending', 'running', 'completed', 'failed');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$;
    """)

    # ── Add 'review' to conversation source enum ──────────────────────
    op.execute(f"ALTER TYPE {SCHEMA}.conversationsource ADD VALUE IF NOT EXISTS 'review';")

    # ── pr_reviews table ───────────────────────────────────────────────
    op.create_table(
        "pr_reviews",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("repo_name", sa.String(255), nullable=False),
        sa.Column("github_owner", sa.String(255), nullable=False),
        sa.Column("github_repo", sa.String(255), nullable=False),
        sa.Column("pr_number", sa.Integer, nullable=False),
        sa.Column("title", sa.Text, nullable=True),
        sa.Column(
            "status",
            ENUM("open", "closed", "merged", "draft", name="prreviewstatus", schema=SCHEMA, create_type=False),
            nullable=False,
            server_default="open",
        ),
        sa.Column("author_login", sa.String(255), nullable=True),
        sa.Column("head_branch", sa.String(255), nullable=True),
        sa.Column("base_branch", sa.String(255), nullable=True),
        sa.Column("head_sha", sa.String(40), nullable=True),
        sa.Column("github_url", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("repo_name", "pr_number", name="uq_pr_reviews_repo_pr"),
        schema=SCHEMA,
    )
    op.create_index("ix_pr_reviews_status", "pr_reviews", ["status"], schema=SCHEMA)
    op.create_index("ix_pr_reviews_author_login", "pr_reviews", ["author_login"], schema=SCHEMA)
    op.create_index("ix_pr_reviews_updated_at", "pr_reviews", ["updated_at"], schema=SCHEMA)

    op.execute(f"""
        CREATE TRIGGER set_updated_at_pr_reviews
        BEFORE UPDATE ON {SCHEMA}.pr_reviews
        FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.set_updated_at();
    """)

    # ── pr_review_iterations table ─────────────────────────────────────
    op.create_table(
        "pr_review_iterations",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "pr_review_id", sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.pr_reviews.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id", sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source",
            ENUM("web", "slack", "webhook", "chat", name="prreviewiterationsource", schema=SCHEMA, create_type=False),
            nullable=False,
        ),
        sa.Column(
            "triggered_by_user_id", sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("head_sha", sa.String(40), nullable=True),
        sa.Column(
            "status",
            ENUM("pending", "running", "completed", "failed", name="prreviewiterationstatus", schema=SCHEMA, create_type=False),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("summary", sa.Text, nullable=True),
        sa.Column("comment_count", sa.Integer, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_pr_review_iterations_pr",
        "pr_review_iterations",
        ["pr_review_id", "created_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_pr_review_iterations_conv",
        "pr_review_iterations",
        ["conversation_id"],
        schema=SCHEMA,
    )

    op.execute(f"""
        CREATE TRIGGER set_updated_at_pr_review_iterations
        BEFORE UPDATE ON {SCHEMA}.pr_review_iterations
        FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.set_updated_at();
    """)

    # ── pr_user_views table ────────────────────────────────────────────
    op.create_table(
        "pr_user_views",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "user_id", sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "pr_review_id", sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.pr_reviews.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("last_viewed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "pr_review_id", name="uq_pr_user_views_user_pr"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_pr_user_views_user",
        "pr_user_views",
        ["user_id", "last_viewed_at"],
        schema=SCHEMA,
    )

    # ── pr_fix_requests table ──────────────────────────────────────────
    op.create_table(
        "pr_fix_requests",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "pr_review_id", sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.pr_reviews.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "iteration_id", sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.pr_review_iterations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "conversation_id", sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("github_comment_id", sa.BigInteger, nullable=False),
        sa.Column("steering_input", sa.Text, nullable=True),
        sa.Column(
            "status",
            ENUM("pending", "running", "completed", "failed", name="prfixrequeststatus", schema=SCHEMA, create_type=False),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("commit_sha", sa.String(40), nullable=True),
        sa.Column(
            "triggered_by_user_id", sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.users.id"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema=SCHEMA,
    )

    op.execute(f"""
        CREATE TRIGGER set_updated_at_pr_fix_requests
        BEFORE UPDATE ON {SCHEMA}.pr_fix_requests
        FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.set_updated_at();
    """)


def downgrade() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS set_updated_at_pr_fix_requests ON {SCHEMA}.pr_fix_requests")
    op.drop_table("pr_fix_requests", schema=SCHEMA)
    op.drop_index("ix_pr_user_views_user", table_name="pr_user_views", schema=SCHEMA)
    op.drop_table("pr_user_views", schema=SCHEMA)
    op.execute(f"DROP TRIGGER IF EXISTS set_updated_at_pr_review_iterations ON {SCHEMA}.pr_review_iterations")
    op.drop_index("ix_pr_review_iterations_conv", table_name="pr_review_iterations", schema=SCHEMA)
    op.drop_index("ix_pr_review_iterations_pr", table_name="pr_review_iterations", schema=SCHEMA)
    op.drop_table("pr_review_iterations", schema=SCHEMA)
    op.execute(f"DROP TRIGGER IF EXISTS set_updated_at_pr_reviews ON {SCHEMA}.pr_reviews")
    op.drop_index("ix_pr_reviews_updated_at", table_name="pr_reviews", schema=SCHEMA)
    op.drop_index("ix_pr_reviews_author_login", table_name="pr_reviews", schema=SCHEMA)
    op.drop_index("ix_pr_reviews_status", table_name="pr_reviews", schema=SCHEMA)
    op.drop_table("pr_reviews", schema=SCHEMA)
    op.execute(f"DROP TYPE IF EXISTS {SCHEMA}.prfixrequeststatus")
    op.execute(f"DROP TYPE IF EXISTS {SCHEMA}.prreviewiterationstatus")
    op.execute(f"DROP TYPE IF EXISTS {SCHEMA}.prreviewiterationsource")
    op.execute(f"DROP TYPE IF EXISTS {SCHEMA}.prreviewstatus")
