"""SessionData repository + PostgresSessionStore.

SessionDataRepository: standard repo using a passed-in session (flush only).
PostgresSessionStore: self-contained store that creates its own sessions
    (used by SDKSessionManager outside of FastAPI request contexts).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import structlog
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strike.db.models.session_data import SessionData

log = structlog.get_logger("strike.db.session_data")


# ── Data transfer object ──────────────────────────────────────────────────


@dataclass
class SessionRecord:
    """A row from the session_data table — used as a lookup result."""

    conversation_id: int
    sdk_session_id: str
    thread_ts: str | None = None
    worktree_path: str | None = None
    model: str | None = None
    plan_mode: bool = False
    can_code: bool = True


# ── Repository (uses caller-provided session, flush only) ─────────────────


class SessionDataRepository:
    """Standard repository for use inside FastAPI request sessions."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_conversation_id(self, conversation_id: int) -> SessionRecord | None:
        stmt = select(SessionData).where(SessionData.conversation_id == conversation_id)
        result = await self.session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return _to_record(row)

    async def get_by_thread_ts(self, thread_ts: str) -> SessionRecord | None:
        stmt = select(SessionData).where(SessionData.thread_ts == thread_ts)
        result = await self.session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None
        return _to_record(row)

    async def upsert(
        self,
        *,
        conversation_id: int,
        sdk_session_id: str,
        thread_ts: str | None = None,
        worktree_path: str | None = None,
        model: str | None = None,
        plan_mode: bool = False,
        can_code: bool = True,
    ) -> SessionData:
        """INSERT ... ON CONFLICT (conversation_id) DO UPDATE."""
        values = {
            "conversation_id": conversation_id,
            "sdk_session_id": sdk_session_id,
            "thread_ts": thread_ts,
            "worktree_path": worktree_path,
            "model": model,
            "plan_mode": plan_mode,
            "can_code": can_code,
        }
        update_set = {
            "sdk_session_id": sdk_session_id,
            "worktree_path": worktree_path,
            "model": model,
            "plan_mode": plan_mode,
            "can_code": can_code,
        }
        # Only update thread_ts if provided (don't overwrite with None)
        if thread_ts is not None:
            update_set["thread_ts"] = thread_ts

        stmt = (
            pg_insert(SessionData)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["conversation_id"],
                set_=update_set,
            )
            .returning(SessionData)
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.scalar_one()


# ── PostgresSessionStore (self-contained, creates own sessions) ───────────


class PostgresSessionStore:
    """Session store backed by PostgreSQL.

    Creates its own DB sessions per operation — safe to use outside of
    FastAPI request contexts (e.g., from SDKSessionManager).

    Replaces the old SQLite-backed SessionStore.
    """

    def __init__(self, session_factory: async_sessionmaker) -> None:
        self._session_factory = session_factory

    async def upsert(
        self,
        *,
        conversation_id: int,
        sdk_session_id: str,
        thread_ts: str | None = None,
        worktree_path: str | None = None,
        model: str | None = None,
        plan_mode: bool = False,
        can_code: bool = True,
    ) -> None:
        """Insert or update a session record."""
        values = {
            "conversation_id": conversation_id,
            "sdk_session_id": sdk_session_id,
            "thread_ts": thread_ts,
            "worktree_path": worktree_path,
            "model": model,
            "plan_mode": plan_mode,
            "can_code": can_code,
        }
        update_set = {
            "sdk_session_id": sdk_session_id,
            "worktree_path": worktree_path,
            "model": model,
            "plan_mode": plan_mode,
            "can_code": can_code,
        }
        if thread_ts is not None:
            update_set["thread_ts"] = thread_ts

        stmt = (
            pg_insert(SessionData)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["conversation_id"],
                set_=update_set,
            )
        )
        async with self._session_factory() as session:
            await session.execute(stmt)
            await session.commit()

    async def lookup_by_conversation_id(self, conversation_id: int) -> SessionRecord | None:
        """Look up a session by conversation ID (web path)."""
        stmt = select(SessionData).where(SessionData.conversation_id == conversation_id)
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            row = result.scalar_one_or_none()
            return _to_record(row) if row else None

    async def lookup_by_thread_ts(self, thread_ts: str) -> SessionRecord | None:
        """Look up a session by Slack thread_ts (Slack path)."""
        stmt = select(SessionData).where(SessionData.thread_ts == thread_ts)
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            row = result.scalar_one_or_none()
            return _to_record(row) if row else None

    async def cleanup(self, max_age_seconds: float) -> int:
        """Delete session records older than max_age_seconds. Returns count deleted."""
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)
        stmt = delete(SessionData).where(SessionData.updated_at < cutoff)
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            await session.commit()
            deleted = result.rowcount
            if deleted:
                log.info("session_store.cleanup", deleted=deleted)
            return deleted


# ── Helpers ───────────────────────────────────────────────────────────────


def _to_record(row: SessionData) -> SessionRecord:
    return SessionRecord(
        conversation_id=row.conversation_id,
        sdk_session_id=row.sdk_session_id,
        thread_ts=row.thread_ts,
        worktree_path=row.worktree_path,
        model=row.model,
        plan_mode=row.plan_mode,
        can_code=row.can_code,
    )
