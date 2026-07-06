"""Initial schema — all Phase 1 tables, indexes, and triggers.

Revision ID: 001
Revises: None
Create Date: 2026-03-14
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ENUM, JSONB, TSVECTOR

# revision identifiers, used by Alembic.
revision: str = "001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "open_agent_tag_schema"


def upgrade() -> None:
    # ── Schema ────────────────────────────────────────────────────────────
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")

    # ── Enum types ────────────────────────────────────────────────────────
    # Created via raw SQL with DO/EXCEPTION to be idempotent and avoid
    # conflicts with SQLAlchemy model metadata auto-creation.
    for name, values in (
        ("conversationsource", ("slack", "web", "desktop")),
        ("conversationstatus", ("active", "completed", "archived")),
        ("accessrole", ("owner", "participant", "viewer")),
        ("messagerole", ("user", "assistant")),
        (
            "parttype",
            (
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
            ),
        ),
    ):
        vals = ", ".join(f"'{v}'" for v in values)
        op.execute(
            f"DO $$ BEGIN "
            f"CREATE TYPE {SCHEMA}.{name} AS ENUM ({vals}); "
            f"EXCEPTION WHEN duplicate_object THEN NULL; "
            f"END $$"
        )

    # ── users ─────────────────────────────────────────────────────────────
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(255), nullable=True),
        sa.Column("slack_user_id", sa.String(50), nullable=True),
        sa.Column("jumpcloud_sub", sa.String(255), nullable=True),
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
        schema=SCHEMA,
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True, schema=SCHEMA)
    op.create_index(
        "ix_users_slack_user_id",
        "users",
        ["slack_user_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("slack_user_id IS NOT NULL"),
    )
    op.create_index(
        "ix_users_jumpcloud_sub",
        "users",
        ["jumpcloud_sub"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("jumpcloud_sub IS NOT NULL"),
    )

    # ── conversations ─────────────────────────────────────────────────────
    op.create_table(
        "conversations",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "owner_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.users.id"),
            nullable=False,
        ),
        sa.Column("title", sa.String(500), nullable=True),
        sa.Column(
            "source",
            ENUM(
                "slack",
                "web",
                "desktop",
                name="conversationsource",
                schema=SCHEMA,
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            ENUM(
                "active",
                "completed",
                "archived",
                name="conversationstatus",
                schema=SCHEMA,
                create_type=False,
            ),
            server_default="active",
            nullable=False,
        ),
        sa.Column("slack_channel_id", sa.String(50), nullable=True),
        sa.Column("slack_thread_ts", sa.String(50), nullable=True),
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
        schema=SCHEMA,
    )
    op.create_index("ix_conversations_owner_id", "conversations", ["owner_id"], schema=SCHEMA)
    op.create_index(
        "ix_conversations_updated_at",
        "conversations",
        [sa.text("updated_at DESC")],
        schema=SCHEMA,
    )

    # ── conversation_access ───────────────────────────────────────────────
    op.create_table(
        "conversation_access",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.users.id"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role",
            ENUM(
                "owner",
                "participant",
                "viewer",
                name="accessrole",
                schema=SCHEMA,
                create_type=False,
            ),
            nullable=False,
        ),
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
        sa.UniqueConstraint("user_id", "conversation_id", name="uq_conversation_access_user_conv"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_conversation_access_user_id",
        "conversation_access",
        ["user_id"],
        schema=SCHEMA,
    )

    # ── messages ──────────────────────────────────────────────────────────
    op.create_table(
        "messages",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.users.id"),
            nullable=True,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "role",
            ENUM(
                "user",
                "assistant",
                name="messagerole",
                schema=SCHEMA,
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("metadata", JSONB, nullable=True),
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
        schema=SCHEMA,
    )
    op.create_index(
        "ix_messages_conversation_sequence",
        "messages",
        ["conversation_id", "sequence"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_messages_user_id",
        "messages",
        ["user_id"],
        schema=SCHEMA,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )

    # ── parts ─────────────────────────────────────────────────────────────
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
            ENUM(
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
        sa.Column("data", JSONB, nullable=False),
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
        schema=SCHEMA,
    )
    op.create_index("ix_parts_message_sequence", "parts", ["message_id", "sequence"], schema=SCHEMA)
    op.create_index(
        "ix_parts_conversation_type",
        "parts",
        ["conversation_id", "type"],
        schema=SCHEMA,
    )

    # ── session_data ──────────────────────────────────────────────────────
    op.create_table(
        "session_data",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("data", JSONB, nullable=False),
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
        schema=SCHEMA,
    )

    # ── memories ──────────────────────────────────────────────────────────
    op.create_table(
        "memories",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey(f"{SCHEMA}.users.id"),
            nullable=True,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("category", sa.String(100), nullable=True),
        sa.Column("source", sa.String(255), nullable=True),
        sa.Column("related_query", sa.Text(), nullable=True),
        sa.Column("access_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("search_vector", TSVECTOR, nullable=True),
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
        schema=SCHEMA,
    )
    op.create_index(
        "ix_memories_user_id",
        "memories",
        ["user_id"],
        schema=SCHEMA,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index(
        "ix_memories_search_vector",
        "memories",
        ["search_vector"],
        schema=SCHEMA,
        postgresql_using="gin",
    )

    # ── Triggers: updated_at ──────────────────────────────────────────────
    # Generic trigger function — reused by all tables.
    op.execute(f"""
        CREATE OR REPLACE FUNCTION {SCHEMA}.set_updated_at()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)

    for table in (
        "users",
        "conversations",
        "conversation_access",
        "messages",
        "parts",
        "session_data",
        "memories",
    ):
        op.execute(f"""
            CREATE TRIGGER trg_{table}_updated_at
            BEFORE UPDATE ON {SCHEMA}.{table}
            FOR EACH ROW
            EXECUTE FUNCTION {SCHEMA}.set_updated_at();
        """)

    # ── Trigger: memories search_vector auto-populate ─────────────────────
    op.execute(f"""
        CREATE OR REPLACE FUNCTION {SCHEMA}.memories_search_vector_update()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.search_vector = to_tsvector('english', COALESCE(NEW.content, ''));
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)

    op.execute(f"""
        CREATE TRIGGER trg_memories_search_vector
        BEFORE INSERT OR UPDATE OF content ON {SCHEMA}.memories
        FOR EACH ROW
        EXECUTE FUNCTION {SCHEMA}.memories_search_vector_update();
    """)


def downgrade() -> None:
    # Drop triggers first
    for table in (
        "users",
        "conversations",
        "conversation_access",
        "messages",
        "parts",
        "session_data",
        "memories",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_updated_at ON {SCHEMA}.{table}")

    op.execute(f"DROP TRIGGER IF EXISTS trg_memories_search_vector ON {SCHEMA}.memories")
    op.execute(f"DROP FUNCTION IF EXISTS {SCHEMA}.set_updated_at()")
    op.execute(f"DROP FUNCTION IF EXISTS {SCHEMA}.memories_search_vector_update()")

    # Drop tables in reverse dependency order
    for table in (
        "memories",
        "session_data",
        "parts",
        "messages",
        "conversation_access",
        "conversations",
        "users",
    ):
        op.drop_table(table, schema=SCHEMA)

    # Drop enum types
    for enum_name in (
        "parttype",
        "messagerole",
        "accessrole",
        "conversationstatus",
        "conversationsource",
    ):
        op.execute(f"DROP TYPE IF EXISTS {SCHEMA}.{enum_name}")

    # Drop schema
    op.execute(f"DROP SCHEMA IF EXISTS {SCHEMA}")
