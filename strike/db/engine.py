"""Async SQLAlchemy engine and session factory."""

from __future__ import annotations

import logging
import ssl
from collections.abc import AsyncIterator

from sqlalchemy import event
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
    _connect_args["ssl"] = ssl.create_default_context()

# ── Engine ────────────────────────────────────────────────────────────
engine = create_async_engine(
    strike_settings.database_url,
    pool_size=strike_settings.database_pool_size,
    max_overflow=strike_settings.database_max_overflow,
    pool_pre_ping=True,
    pool_recycle=3600,
    connect_args=_connect_args,
)

# ── Lakebase OAuth token injection ──────────────────────────────────────
# Per Databricks docs, inject a fresh token per connection via do_connect.
# Also override the username to match the token's `sub` claim (email for
# users, client ID for service principals).
if strike_settings.lakebase_enabled:
    from strike.db.lakebase import LakebaseTokenProvider

    _token_provider = LakebaseTokenProvider(
        databricks_host=strike_settings.databricks_host,
        endpoint=strike_settings.lakebase_endpoint,
    )

    @event.listens_for(engine.sync_engine, "do_connect")
    def _inject_lakebase_token(dialect, conn_rec, cargs, cparams):
        token = _token_provider.get_token()
        cparams["password"] = token
        if _token_provider.username:
            cparams["user"] = _token_provider.username
        log.info("Injected Lakebase token for user=%s", cparams.get("user", "?"))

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
