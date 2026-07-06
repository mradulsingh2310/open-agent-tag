"""Add avatar_sync_status column to users table.

Revision ID: 007
Revises: 006
Create Date: 2026-03-17
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "007"
down_revision: Union[str, None] = "006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "avatar_sync_status",
            sa.String(20),
            nullable=False,
            server_default="not_synced",
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("users", "avatar_sync_status", schema=SCHEMA)
