"""Make memories.user_id NOT NULL — all memories are user-scoped.

Drops any rows with NULL user_id (legacy global memories), then alters
the column to NOT NULL.

Revision ID: 003
Revises: 002
Create Date: 2026-03-15
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "003"
down_revision: Union[str, None] = "002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    # Remove any existing global (NULL user_id) memories — starting fresh
    op.execute(sa.text(f"DELETE FROM {SCHEMA}.memories WHERE user_id IS NULL"))

    # Make user_id NOT NULL
    op.alter_column(
        "memories",
        "user_id",
        nullable=False,
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.alter_column(
        "memories",
        "user_id",
        nullable=True,
        schema=SCHEMA,
    )
