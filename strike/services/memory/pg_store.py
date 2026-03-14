"""PostgreSQL-backed memory store — user-scoped, full-text search.

Self-contained store that manages its own DB sessions (same pattern as
PostgresSessionStore).  Safe to use from ToolDispatcher, agent runner, or
any context outside of a FastAPI request.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import async_sessionmaker

from strike.db.repositories.memory_repo import MemoryRepository

log = structlog.get_logger("strike.services.memory.pg_store")


def _memory_to_dict(memory: Any) -> dict[str, Any]:
    """Convert a Memory ORM instance to a JSON-serializable dict."""
    return {
        "id": memory.id,
        "content": memory.content,
        "category": memory.category,
        "source": memory.source,
        "related_query": memory.related_query,
        "access_count": memory.access_count,
        "created_at": (
            memory.created_at.isoformat() if isinstance(memory.created_at, datetime) else None
        ),
    }


class PostgresMemoryStore:
    """User-scoped memory store backed by PostgreSQL full-text search.

    Creates its own DB sessions per operation — safe to use outside of
    FastAPI request contexts (e.g., from the ToolDispatcher).

    Replaces the old SQLite-backed MemoryStore.
    """

    def __init__(self, session_factory: async_sessionmaker) -> None:
        self._session_factory = session_factory

    async def store(
        self,
        *,
        content: str,
        user_id: int,
        category: str | None = None,
        source: str | None = None,
        related_query: str | None = None,
    ) -> dict[str, Any]:
        """Store a memory for a user.  Returns a structured dict of the created memory."""
        async with self._session_factory() as session:
            repo = MemoryRepository(session)
            memory = await repo.store(
                content=content,
                user_id=user_id,
                category=category,
                source=source,
                related_query=related_query,
            )
            await session.commit()
            await session.refresh(memory, ["id", "created_at"])
            result = _memory_to_dict(memory)
            log.info(
                "memory.stored",
                memory_id=result["id"],
                user_id=user_id,
                category=category,
            )
            return result

    async def search(
        self,
        query: str,
        user_id: int,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Search memories for a user.  Returns a list of structured dicts."""
        async with self._session_factory() as session:
            repo = MemoryRepository(session)
            memories = await repo.search(query=query, user_id=user_id, limit=limit)

            # Increment access counts for returned results
            for mem in memories:
                await repo.increment_access(mem.id)
            await session.commit()

            results = [_memory_to_dict(m) for m in memories]
            log.debug(
                "memory.search",
                query=query,
                user_id=user_id,
                result_count=len(results),
            )
            return results
