"""Persistent session store backed by SQLite.

Maps Slack thread_ts → SDK session IDs so Strike can resume
Claude CLI sessions across restarts, subprocess death, and TTL expiry.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

import aiosqlite

log = logging.getLogger("strike.session_store")

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS sessions (
    thread_ts      TEXT PRIMARY KEY,
    channel        TEXT NOT NULL,
    sdk_session_id TEXT NOT NULL,
    worktree_path  TEXT,
    model          TEXT,
    plan_mode      INTEGER DEFAULT 0,
    can_code       INTEGER DEFAULT 1,
    created_at     REAL NOT NULL,
    last_active    REAL NOT NULL
)
"""


@dataclass
class SessionRecord:
    """A row from the sessions table."""

    thread_ts: str
    channel: str
    sdk_session_id: str
    worktree_path: str | None = None
    model: str | None = None
    plan_mode: bool = False
    can_code: bool = True
    created_at: float = 0.0
    last_active: float = 0.0


class SessionStore:
    """Async SQLite store for thread_ts → sdk_session_id mappings."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        self._db: aiosqlite.Connection | None = None

    async def init(self) -> None:
        """Open the database and create the table if needed."""
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(self._db_path)
        await self._db.execute(_CREATE_TABLE)
        await self._db.commit()
        log.info("Session store initialized at %s", self._db_path)

    async def close(self) -> None:
        """Close the database connection."""
        if self._db:
            await self._db.close()
            self._db = None

    async def upsert(
        self,
        *,
        thread_ts: str,
        channel: str,
        sdk_session_id: str,
        worktree_path: str | None = None,
        model: str | None = None,
        plan_mode: bool = False,
        can_code: bool = True,
    ) -> None:
        """Insert or update a session mapping."""
        assert self._db is not None, "SessionStore not initialized"
        now = time.time()
        await self._db.execute(
            """
            INSERT INTO sessions
                (thread_ts, channel, sdk_session_id, worktree_path,
                 model, plan_mode, can_code, created_at, last_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(thread_ts) DO UPDATE SET
                sdk_session_id = excluded.sdk_session_id,
                worktree_path  = COALESCE(excluded.worktree_path, sessions.worktree_path),
                model          = COALESCE(excluded.model, sessions.model),
                plan_mode      = excluded.plan_mode,
                can_code       = excluded.can_code,
                last_active    = excluded.last_active
            """,
            (
                thread_ts,
                channel,
                sdk_session_id,
                worktree_path,
                model,
                int(plan_mode),
                int(can_code),
                now,
                now,
            ),
        )
        await self._db.commit()

    async def lookup(self, thread_ts: str) -> SessionRecord | None:
        """Look up a session by thread_ts. Returns None if not found."""
        assert self._db is not None, "SessionStore not initialized"
        async with self._db.execute(
            "SELECT * FROM sessions WHERE thread_ts = ?", (thread_ts,)
        ) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None
            return SessionRecord(
                thread_ts=row[0],
                channel=row[1],
                sdk_session_id=row[2],
                worktree_path=row[3],
                model=row[4],
                plan_mode=bool(row[5]),
                can_code=bool(row[6]),
                created_at=row[7],
                last_active=row[8],
            )

    async def cleanup(self, max_age_seconds: float) -> int:
        """Delete records older than max_age_seconds. Returns count deleted."""
        assert self._db is not None, "SessionStore not initialized"
        cutoff = time.time() - max_age_seconds
        cursor = await self._db.execute(
            "DELETE FROM sessions WHERE last_active < ?", (cutoff,)
        )
        await self._db.commit()
        deleted = cursor.rowcount
        if deleted:
            log.info("Cleaned up %d expired session records", deleted)
        return deleted
