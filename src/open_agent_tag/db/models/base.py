"""SQLAlchemy declarative base, mixins, and Snowflake ID generator instance."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, MetaData, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from open_agent_tag.common.config.settings import open_agent_tag_settings
from open_agent_tag.common.snowflake import SnowflakeGenerator

# Global Snowflake ID generator — single instance per process.
snowflake_gen = SnowflakeGenerator(instance=open_agent_tag_settings.snowflake_instance_id)

# Naming conventions for constraints — makes Alembic autogenerate deterministic.
convention = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

SCHEMA = open_agent_tag_settings.database_schema


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=convention, schema=SCHEMA)


class SnowflakeIDMixin:
    """Provides a Snowflake-based ``id`` primary key."""

    id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, default=lambda: next(snowflake_gen)
    )


class TimestampMixin:
    """Provides ``created_at`` and ``updated_at`` columns.

    ``created_at``: DB default ``now()`` — set once on INSERT.
    ``updated_at``: DB default ``now()`` on INSERT, updated by a DB trigger
    on every UPDATE.  The ORM does NOT set onupdate — the trigger handles it.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
