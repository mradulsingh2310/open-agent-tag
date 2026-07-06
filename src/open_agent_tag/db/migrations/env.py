"""Alembic environment — async PostgreSQL migrations."""

from __future__ import annotations

import asyncio
import ssl
from logging.config import fileConfig

from alembic import context
from sqlalchemy import make_url, pool, text
from sqlalchemy.ext.asyncio import create_async_engine

from open_agent_tag.common.config.settings import open_agent_tag_settings
from open_agent_tag.db.models import Base  # noqa: F401 — registers all models

# Alembic Config object
config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

SCHEMA = open_agent_tag_settings.database_schema


def _build_migration_engine():
    """Build a one-shot async engine for migrations.

    For Lakebase: fetches a fresh OAuth token and bakes it into the URL
    so asyncpg receives it through normal URL parsing (no async_creator_fn).
    """
    connect_args: dict = {
        "server_settings": {"search_path": SCHEMA},
    }

    if open_agent_tag_settings.lakebase_enabled:
        from open_agent_tag.db.lakebase import LakebaseTokenProvider

        tp = LakebaseTokenProvider(
            databricks_host=open_agent_tag_settings.databricks_host,
            endpoint=open_agent_tag_settings.lakebase_endpoint,
        )
        token = tp.get_token()

        url = make_url(open_agent_tag_settings.database_url)
        url = url.set(password=token, username=tp.username or url.username)
        db_url = url.render_as_string(hide_password=False)
        connect_args["ssl"] = ssl.create_default_context()
    else:
        db_url = open_agent_tag_settings.database_url

    return create_async_engine(db_url, poolclass=pool.NullPool, connect_args=connect_args)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode — emit SQL to stdout."""
    url = open_agent_tag_settings.database_url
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
    connectable = _build_migration_engine()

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
