"""Async SQLAlchemy engine and session factory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ssl
from collections.abc import AsyncIterator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from open_agent_tag.common.config.settings import open_agent_tag_settings

log = logging.getLogger("open_agent_tag.db.engine")


# ── Suppress cosmetic CancelledError from connection pool ─────────────
# When a client disconnects during an SSE stream, SQLAlchemy's pool may
# log an ERROR from do_terminate → asyncio.shield inside a greenlet.
# This is harmless — pool_pre_ping recovers the connection on next use.
# See: https://github.com/sqlalchemy/sqlalchemy/discussions/11128
class _SuppressPoolCancelledError(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.ERROR and record.exc_info:
            exc = record.exc_info[1]
            if isinstance(exc, asyncio.CancelledError):
                return False
        return True


logging.getLogger("sqlalchemy.pool").addFilter(_SuppressPoolCancelledError())

# ── Build connect_args ────────────────────────────────────────────────
_connect_args: dict = {
    "server_settings": {"search_path": open_agent_tag_settings.database_schema},
}

if open_agent_tag_settings.lakebase_enabled:
    _connect_args["ssl"] = ssl.create_default_context()

# ── Engine ────────────────────────────────────────────────────────────
engine = create_async_engine(
    open_agent_tag_settings.database_url,
    pool_size=open_agent_tag_settings.database_pool_size,
    max_overflow=open_agent_tag_settings.database_max_overflow,
    pool_pre_ping=True,
    pool_recycle=3600,
    connect_args=_connect_args,
)

# ── Lakebase OAuth token injection ──────────────────────────────────────
# Per Databricks docs, inject a fresh token per connection via do_connect.
# Also override the username to match the token's `sub` claim (email for
# users, client ID for service principals).
if open_agent_tag_settings.lakebase_enabled:
    from open_agent_tag.db.lakebase import LakebaseTokenProvider

    _token_provider = LakebaseTokenProvider(
        databricks_host=open_agent_tag_settings.databricks_host,
        endpoint=open_agent_tag_settings.lakebase_endpoint,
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

    On CancelledError (client disconnect / SSE teardown) the underlying
    connection is *invalidated* so the pool discards it outright instead
    of attempting a graceful terminate (which fails inside the greenlet
    adapter and logs a noisy ERROR).
    """
    session = AsyncSessionFactory()
    try:
        yield session
        await session.commit()
    except asyncio.CancelledError:
        # Invalidate tells the pool to throw away this connection rather
        # than trying do_terminate → asyncio.shield inside a greenlet,
        # which is the code path that produces the ERROR log.
        with contextlib.suppress(Exception):
            conn = await session.connection()
            await conn.invalidate()
        raise
    except Exception:
        with contextlib.suppress(Exception):
            await session.rollback()
        raise
    finally:
        with contextlib.suppress(Exception):
            await session.close()
