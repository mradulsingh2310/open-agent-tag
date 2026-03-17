"""Async SQLAlchemy engine and session factory."""

from __future__ import annotations

import logging
import ssl
from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from strike.common.config.settings import strike_settings

log = logging.getLogger("strike.db.engine")

# ── Build connect_args ────────────────────────────────────────────────
_connect_args: dict = {
    "server_settings": {"search_path": strike_settings.database_schema},
}

if strike_settings.lakebase_enabled:
    import asyncpg as _asyncpg

    from strike.db.lakebase import LakebaseTokenProvider

    _connect_args["ssl"] = ssl.create_default_context()

    _token_provider = LakebaseTokenProvider(
        databricks_host=strike_settings.databricks_host,
        endpoint=strike_settings.lakebase_endpoint,
    )

    async def _connect_with_token(*args, **kwargs):
        """Wrap asyncpg.connect() to inject a fresh OAuth token."""
        token = _token_provider.get_token()
        kwargs["password"] = token
        log.info(
            "Injecting Lakebase token (len=%d, prefix=%s…) for user=%s",
            len(token),
            token[:8],
            kwargs.get("user", "?"),
        )
        return await _asyncpg.connect(*args, **kwargs)

    _connect_args["async_creator_fn"] = _connect_with_token

# ── Engine ────────────────────────────────────────────────────────────
engine = create_async_engine(
    strike_settings.database_url,
    pool_size=strike_settings.database_pool_size,
    max_overflow=strike_settings.database_max_overflow,
    pool_pre_ping=True,
    pool_recycle=3600,
    connect_args=_connect_args,
)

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
