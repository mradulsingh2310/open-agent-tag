"""Add cost tracking columns to pr_review_iterations.

Revision ID: 011
Revises: 010
Create Date: 2026-03-24
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "011"
down_revision: Union[str, None] = "010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    op.add_column(
        "pr_review_iterations",
        sa.Column("cost_usd", sa.Float, nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "pr_review_iterations",
        sa.Column("input_tokens", sa.Integer, nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "pr_review_iterations",
        sa.Column("output_tokens", sa.Integer, nullable=True),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("pr_review_iterations", "output_tokens", schema=SCHEMA)
    op.drop_column("pr_review_iterations", "input_tokens", schema=SCHEMA)
    op.drop_column("pr_review_iterations", "cost_usd", schema=SCHEMA)
