"""Alembic environment — async PostgreSQL migrations."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import create_async_engine

from strike.common.config.settings import strike_settings
from strike.db.models import Base  # noqa: F401 — registers all models

# Alembic Config object
config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

SCHEMA = strike_settings.database_schema


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode — emit SQL to stdout."""
    url = strike_settings.database_url
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table_schema=SCHEMA,
        include_schemas=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table_schema=SCHEMA,
        include_schemas=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations in 'online' mode — connect to the database."""
    connectable = create_async_engine(
        strike_settings.database_url,
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        # Create the schema if it doesn't exist
        await connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
        await connection.commit()

        # Set search_path so unqualified table references resolve correctly
        await connection.execute(text(f"SET search_path TO {SCHEMA}"))

        await connection.run_sync(do_run_migrations)

        # Explicitly commit — run_sync with transactional DDL doesn't
        # auto-commit through the async wrapper.
        await connection.commit()

    await connectable.dispose()


def run_migrations_online() -> None:
    """Entrypoint for online migrations."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
