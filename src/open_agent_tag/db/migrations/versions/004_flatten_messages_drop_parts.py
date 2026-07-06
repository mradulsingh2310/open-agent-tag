"""Flatten messages: move content from parts into messages table, drop parts.

Every piece of content (text, tool calls, file diffs, etc.) becomes its own
row in the messages table with a ``type``, ``text``, and optional ``call_id``.

Revision ID: 004
Revises: 003
Create Date: 2026-03-15
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    # 1. Rename the PG enum parttype → messagetype
    op.execute(sa.text(f"ALTER TYPE {SCHEMA}.parttype RENAME TO messagetype"))

    # 2. Add new columns to messages
    op.add_column(
        "messages",
        sa.Column(
            "type",
            sa.Enum(
                "text",
                "reasoning",
                "tool",
                "file",
                "agent_status",
                "file_diff",
                "step_start",
                "step_finish",
                "snapshot",
                "subtask",
                "error",
                name="messagetype",
                schema=SCHEMA,
                create_type=False,
            ),
            nullable=True,  # nullable for now, backfill then make NOT NULL
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "messages",
        sa.Column("text", sa.Text(), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "messages",
        sa.Column("call_id", sa.String(100), nullable=True),
        schema=SCHEMA,
    )

    # 3. Backfill: set type='text' on existing message rows
    op.execute(sa.text(f"UPDATE {SCHEMA}.messages SET type = 'text' WHERE type IS NULL"))

    # 4. Make type NOT NULL
    op.alter_column("messages", "type", nullable=False, schema=SCHEMA)

    # 5. Handle user_id NULL rows: set to conversation owner
    op.execute(
        sa.text(
            f"""
            UPDATE {SCHEMA}.messages m
            SET user_id = c.owner_id
            FROM {SCHEMA}.conversations c
            WHERE m.conversation_id = c.id
              AND m.user_id IS NULL
            """
        )
    )
    # For any remaining NULLs (shouldn't happen, but safety), set to 0
    op.execute(
        sa.text(f"UPDATE {SCHEMA}.messages SET user_id = 0 WHERE user_id IS NULL")
    )

    # 6. Make user_id NOT NULL
    op.alter_column("messages", "user_id", nullable=False, schema=SCHEMA)

    # 7. Drop parts table
    op.drop_table("parts", schema=SCHEMA)

    # 8. Create new indexes
    op.create_index(
        "ix_messages_conversation_type",
        "messages",
        ["conversation_id", "type"],
        schema=SCHEMA,
    )
    op.execute(
        sa.text(
            f"""
            CREATE INDEX ix_messages_call_id
            ON {SCHEMA}.messages (call_id)
            WHERE call_id IS NOT NULL
            """
        )
    )


def downgrade() -> None:
    # Drop new indexes
    op.execute(sa.text(f"DROP INDEX IF EXISTS {SCHEMA}.ix_messages_call_id"))
    op.drop_index("ix_messages_conversation_type", table_name="messages", schema=SCHEMA)

    # Make user_id nullable again
    op.alter_column("messages", "user_id", nullable=True, schema=SCHEMA)

    # Drop new columns
    op.drop_column("messages", "call_id", schema=SCHEMA)
    op.drop_column("messages", "text", schema=SCHEMA)
    op.drop_column("messages", "type", schema=SCHEMA)

    # Rename enum back
    op.execute(sa.text(f"ALTER TYPE {SCHEMA}.messagetype RENAME TO parttype"))

    # Recreate parts table
    op.create_table(
        "parts",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "message_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "text",
                "reasoning",
                "tool",
                "file",
                "agent_status",
                "file_diff",
                "step_start",
                "step_finish",
                "snapshot",
                "subtask",
                "error",
                name="parttype",
                schema=SCHEMA,
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("data", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_parts_message_sequence", "parts", ["message_id", "sequence"], schema=SCHEMA
    )
    op.create_index(
        "ix_parts_conversation_type",
        "parts",
        ["conversation_id", "type"],
        schema=SCHEMA,
    )
