"""Add model preference columns to users table.

Revision ID: 005
Revises: 004
Create Date: 2026-03-16
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "005"
down_revision: Union[str, None] = "004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("preferred_model", sa.String(100), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "users",
        sa.Column(
            "preferred_thinking_enabled",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "users",
        sa.Column(
            "preferred_thinking_budget",
            sa.String(20),
            nullable=False,
            server_default="medium",
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("users", "preferred_thinking_budget", schema=SCHEMA)
    op.drop_column("users", "preferred_thinking_enabled", schema=SCHEMA)
    op.drop_column("users", "preferred_model", schema=SCHEMA)
