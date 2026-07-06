"""Add message branching tables for response regeneration.

Revision ID: 008
Revises: 007
Create Date: 2026-03-18
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "008"
down_revision: Union[str, None] = "007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    # ── message_branches table ────────────────────────────────────────
    op.create_table(
        "message_branches",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "conversation_id",
            sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parent_branch_id",
            sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.message_branches.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("branch_point_seq", sa.Integer, nullable=False),
        sa.Column("branch_index", sa.Integer, nullable=False, server_default="0"),
        sa.Column("sdk_session_id", sa.String(255), nullable=True),
        sa.Column("retry_mode", sa.String(50), nullable=True),
        sa.Column("retry_instruction", sa.Text, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "conversation_id",
            "branch_point_seq",
            "branch_index",
            name="uq_message_branches_conv_seq_idx",
        ),
        schema=SCHEMA,
    )

    # Apply updated_at trigger
    op.execute(f"""
        CREATE TRIGGER set_updated_at_message_branches
        BEFORE UPDATE ON {SCHEMA}.message_branches
        FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.set_updated_at();
    """)

    # ── conversation_active_branches table ────────────────────────────
    op.create_table(
        "conversation_active_branches",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "conversation_id",
            sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("branch_point_seq", sa.Integer, nullable=False),
        sa.Column(
            "active_branch_id",
            sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.message_branches.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.UniqueConstraint(
            "conversation_id",
            "branch_point_seq",
            name="uq_conversation_active_branches_conv_seq",
        ),
        schema=SCHEMA,
    )

    # Apply updated_at trigger (needs columns first)
    # No updated_at on this table — it's a simple lookup

    # ── Add branch_id to messages ─────────────────────────────────────
    op.add_column(
        "messages",
        sa.Column(
            "branch_id",
            sa.BigInteger,
            sa.ForeignKey(f"{SCHEMA}.message_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_messages_conv_branch_seq",
        "messages",
        ["conversation_id", "branch_id", "sequence"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("ix_messages_conv_branch_seq", table_name="messages", schema=SCHEMA)
    op.drop_column("messages", "branch_id", schema=SCHEMA)
    op.execute(f"DROP TRIGGER IF EXISTS set_updated_at_message_branches ON {SCHEMA}.message_branches")
    op.drop_table("conversation_active_branches", schema=SCHEMA)
    op.drop_table("message_branches", schema=SCHEMA)
