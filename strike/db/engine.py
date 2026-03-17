"""Async SQLAlchemy engine and session factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from strike.common.config.settings import strike_settings

log = logging.getLogger("strike.db.engine")

engine = create_async_engine(
    strike_settings.database_url,
    pool_size=strike_settings.database_pool_size,
    max_overflow=strike_settings.database_max_overflow,
    pool_pre_ping=True,
    pool_recycle=3600,
    connect_args={
        "server_settings": {"search_path": strike_settings.database_schema},
    },
)

# ── Lakebase OAuth token injection ──────────────────────────────────────
if strike_settings.lakebase_enabled:
    from strike.db.lakebase import LakebaseTokenProvider

    _token_provider = LakebaseTokenProvider(
        databricks_host=strike_settings.databricks_host,
        endpoint=strike_settings.lakebase_endpoint,
    )

    @event.listens_for(engine.sync_engine, "do_connect")
    def _inject_lakebase_token(dialect, conn_rec, cargs, cparams):
        cparams["password"] = _token_provider.get_token()
        log.debug("Injected fresh Lakebase OAuth token into connection")

# ────────────────────────────────────────────────────────────────────────

AsyncSessionFactory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency — yields an async DB session.

    Single transaction per request:
    - On success (no exception): auto-commit
    - On exception: auto-rollback, then re-raise

    Repositories call flush() only — they never commit.
    """
    async with AsyncSessionFactory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
