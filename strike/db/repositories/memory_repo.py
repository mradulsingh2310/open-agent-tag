"""Memory repository — store, search (FTS), and access tracking."""

from __future__ import annotations

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from strike.db.models.memory import Memory


class MemoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def store(
        self,
        content: str,
        category: str | None = None,
        source: str | None = None,
        related_query: str | None = None,
        user_id: int | None = None,
    ) -> Memory:
        memory = Memory(
            content=content,
            category=category,
            source=source,
            related_query=related_query,
            user_id=user_id,
        )
        self.session.add(memory)
        await self.session.flush()
        return memory

    async def search(
        self,
        query: str,
        user_id: int | None = None,
        limit: int = 5,
    ) -> list[Memory]:
        """PostgreSQL full-text search with ts_rank ordering.

        If *user_id* is provided, returns the user's memories **plus** global
        memories (``user_id IS NULL``).
        """
        ts_query = func.plainto_tsquery("english", query)
        rank = func.ts_rank(Memory.search_vector, ts_query)

        stmt = select(Memory).where(Memory.search_vector.op("@@")(ts_query))

        if user_id is not None:
            stmt = stmt.where((Memory.user_id == user_id) | (Memory.user_id.is_(None)))

        stmt = stmt.order_by(rank.desc()).limit(limit)

        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def increment_access(self, memory_id: int) -> None:
        memory = await self.session.get(Memory, memory_id)
        if memory is None:
            raise ValueError(f"Memory {memory_id} not found")
        memory.access_count = Memory.access_count + 1
        await self.session.flush()
        await self.session.refresh(memory, ["access_count"])
