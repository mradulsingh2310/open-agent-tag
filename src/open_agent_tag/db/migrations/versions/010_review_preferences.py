"""Add review_preferences table.

Revision ID: 010
Revises: 009
Create Date: 2026-03-24
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "010"
down_revision: Union[str, None] = "009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    op.create_table(
        "review_preferences",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("repo", sa.String(255), nullable=False),
        sa.Column("pattern", sa.Text, nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("source_author", sa.String(100), nullable=False),
        sa.Column("source_pr", sa.Integer, nullable=False),
        sa.Column("source_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("disputed_by", sa.String(100), nullable=True),
        sa.Column("disputed_reason", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_review_preferences_repo",
        "review_preferences",
        ["repo"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_review_preferences_repo_status",
        "review_preferences",
        ["repo", "status"],
        schema=SCHEMA,
    )
    op.execute(f"""
        CREATE TRIGGER set_updated_at_review_preferences
        BEFORE UPDATE ON {SCHEMA}.review_preferences
        FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.set_updated_at();
    """)


def downgrade() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS set_updated_at_review_preferences ON {SCHEMA}.review_preferences")
    op.drop_index("ix_review_preferences_repo_status", table_name="review_preferences", schema=SCHEMA)
    op.drop_index("ix_review_preferences_repo", table_name="review_preferences", schema=SCHEMA)
    op.drop_table("review_preferences", schema=SCHEMA)
