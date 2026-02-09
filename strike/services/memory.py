"""SQLite + FTS5 memory system for learned facts, corrections, and mappings."""

from __future__ import annotations

import logging
from pathlib import Path

import aiosqlite

log = logging.getLogger("strike.memory")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    category TEXT NOT NULL,
    source TEXT NOT NULL,
    related_query TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    access_count INTEGER DEFAULT 0
);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content, related_query, category,
    content=memories, content_rowid=id,
    tokenize='porter unicode61'
);

-- Triggers to keep FTS in sync
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, related_query, category)
    VALUES (new.id, new.content, new.related_query, new.category);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, related_query, category)
    VALUES ('delete', old.id, old.content, old.related_query, old.category);
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, related_query, category)
    VALUES ('delete', old.id, old.content, old.related_query, old.category);
    INSERT INTO memories_fts(rowid, content, related_query, category)
    VALUES (new.id, new.content, new.related_query, new.category);
END;
"""


class MemoryStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db: aiosqlite.Connection | None = None

    async def initialize(self) -> None:
        """Create the database and tables."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(str(self._db_path))
        await self._db.executescript(_SCHEMA)
        await self._db.commit()
        log.info("Memory DB initialized at %s", self._db_path)

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    async def store(
        self,
        content: str,
        category: str,
        source: str,
        related_query: str | None = None,
    ) -> str:
        """Store a new memory. Returns confirmation."""
        assert self._db is not None
        await self._db.execute(
            "INSERT INTO memories (content, category, source, related_query) VALUES (?, ?, ?, ?)",
            (content, category, source, related_query),
        )
        await self._db.commit()
        return f"Stored memory ({category}): {content[:80]}..."

    async def search(self, query: str, limit: int = 5) -> str:
        """Search memories using FTS5. Returns formatted results."""
        assert self._db is not None

        # FTS5 search with ranking
        sql = """
            SELECT m.id, m.content, m.category, m.source, m.related_query,
                   rank
            FROM memories_fts
            JOIN memories m ON m.id = memories_fts.rowid
            WHERE memories_fts MATCH ?
            ORDER BY rank
            LIMIT ?
        """

        try:
            cursor = await self._db.execute(sql, (query, limit))
            rows = await cursor.fetchall()
        except Exception:
            # FTS query syntax might fail — fall back to LIKE
            sql_fallback = """
                SELECT id, content, category, source, related_query
                FROM memories
                WHERE content LIKE ? OR related_query LIKE ?
                ORDER BY created_at DESC
                LIMIT ?
            """
            like = f"%{query}%"
            cursor = await self._db.execute(sql_fallback, (like, like, limit))
            rows = await cursor.fetchall()

        if not rows:
            return "No memories found."

        # Bump access counts
        ids = [row[0] for row in rows]
        placeholders = ",".join("?" * len(ids))
        await self._db.execute(
            f"UPDATE memories SET access_count = access_count + 1 WHERE id IN ({placeholders})",
            ids,
        )
        await self._db.commit()

        lines = []
        for row in rows:
            content = row[1]
            category = row[2]
            source = row[3]
            lines.append(f"• [{category}/{source}] {content}")

        return "\n".join(lines)
