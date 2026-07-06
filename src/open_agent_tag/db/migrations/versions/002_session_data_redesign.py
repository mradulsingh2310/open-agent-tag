"""Redesign session_data table — drop JSONB data column, add structured columns.

Replaces the generic JSONB blob with explicit columns for SDK session metadata,
supporting both web (conversation_id lookup) and Slack (thread_ts lookup).

Revision ID: 002
Revises: 001
Create Date: 2026-03-14
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    # Drop the old JSONB data column
    op.drop_column("session_data", "data", schema=SCHEMA)

    # Add structured columns
    op.add_column(
        "session_data",
        sa.Column("sdk_session_id", sa.String(255), nullable=False, server_default=""),
        schema=SCHEMA,
    )
    op.add_column(
        "session_data",
        sa.Column("thread_ts", sa.String(50), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "session_data",
        sa.Column("worktree_path", sa.String(500), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "session_data",
        sa.Column("model", sa.String(100), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "session_data",
        sa.Column(
            "plan_mode",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "session_data",
        sa.Column(
            "can_code",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        schema=SCHEMA,
    )

    # Remove the server_default on sdk_session_id now that column is added
    op.alter_column(
        "session_data",
        "sdk_session_id",
        server_default=None,
        schema=SCHEMA,
    )

    # Partial unique index on thread_ts (only for non-NULL values)
    op.create_index(
        "ix_session_data_thread_ts",
        "session_data",
        ["thread_ts"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("thread_ts IS NOT NULL"),
    )

    # Index on sdk_session_id for lookups
    op.create_index(
        "ix_session_data_sdk_session_id",
        "session_data",
        ["sdk_session_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("ix_session_data_sdk_session_id", table_name="session_data", schema=SCHEMA)
    op.drop_index("ix_session_data_thread_ts", table_name="session_data", schema=SCHEMA)

    op.drop_column("session_data", "can_code", schema=SCHEMA)
    op.drop_column("session_data", "plan_mode", schema=SCHEMA)
    op.drop_column("session_data", "model", schema=SCHEMA)
    op.drop_column("session_data", "worktree_path", schema=SCHEMA)
    op.drop_column("session_data", "thread_ts", schema=SCHEMA)
    op.drop_column("session_data", "sdk_session_id", schema=SCHEMA)

    # Re-add the original data column
    from sqlalchemy.dialects.postgresql import JSONB

    op.add_column(
        "session_data",
        sa.Column("data", JSONB, nullable=False, server_default=sa.text("'{}'")),
        schema=SCHEMA,
    )
    op.alter_column(
        "session_data",
        "data",
        server_default=None,
        schema=SCHEMA,
    )
