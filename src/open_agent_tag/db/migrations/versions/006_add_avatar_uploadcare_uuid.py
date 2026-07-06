"""Add avatar_uploadcare_uuid column to users table.

Revision ID: 006
Revises: 005
Create Date: 2026-03-17
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "006"
down_revision: Union[str, None] = "005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("avatar_uploadcare_uuid", sa.String(36), nullable=True),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("users", "avatar_uploadcare_uuid", schema=SCHEMA)
