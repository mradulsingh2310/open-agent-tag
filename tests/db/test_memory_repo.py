"""Integration tests for MemoryRepository."""

from __future__ import annotations

import pytest

from strike.db.repositories.memory_repo import MemoryRepository

pytestmark = pytest.mark.asyncio


async def test_store_memory(db_session):
    repo = MemoryRepository(db_session)
    mem = await repo.store(
        content="Python is a programming language",
        category="tech",
        source="test",
    )

    assert mem.id is not None
    assert mem.content == "Python is a programming language"
    assert mem.category == "tech"
    assert mem.access_count == 0
    assert mem.user_id is None  # global memory


async def test_store_user_scoped_memory(db_session, user_factory):
    user = await user_factory()
    repo = MemoryRepository(db_session)

    mem = await repo.store(
        content="User prefers dark mode",
        category="preference",
        user_id=user.id,
    )

    assert mem.user_id == user.id


async def test_full_text_search(db_session):
    repo = MemoryRepository(db_session)

    await repo.store(content="PostgreSQL is a relational database system")
    await repo.store(content="Redis is an in-memory key-value store")
    await repo.store(content="Python web frameworks include Django and Flask")

    results = await repo.search("database")
    assert len(results) >= 1
    assert any("PostgreSQL" in m.content for m in results)


async def test_search_user_scoped(db_session, user_factory):
    user1 = await user_factory()
    user2 = await user_factory()
    repo = MemoryRepository(db_session)

    # Global memory
    await repo.store(content="Global knowledge about deployment pipelines")
    # User1's memory
    await repo.store(
        content="User1 prefers blue deployment strategy",
        user_id=user1.id,
    )
    # User2's memory
    await repo.store(
        content="User2 deployment uses canary releases",
        user_id=user2.id,
    )

    # User1 search: should see global + user1's, NOT user2's
    results = await repo.search("deployment", user_id=user1.id)
    contents = [m.content for m in results]
    assert any("Global" in c for c in contents)
    assert any("User1" in c for c in contents)
    assert not any("User2" in c for c in contents)


async def test_search_no_results(db_session):
    repo = MemoryRepository(db_session)
    await repo.store(content="Completely unrelated text about cooking")

    results = await repo.search("quantum physics entanglement")
    assert len(results) == 0


async def test_increment_access(db_session):
    repo = MemoryRepository(db_session)
    mem = await repo.store(content="Some useful knowledge")
    assert mem.access_count == 0

    await repo.increment_access(mem.id)

    # Re-fetch to verify
    refreshed = await db_session.get(type(mem), mem.id)
    assert refreshed.access_count == 1


async def test_increment_access_not_found(db_session):
    repo = MemoryRepository(db_session)
    with pytest.raises(ValueError, match="not found"):
        await repo.increment_access(999999999)


async def test_search_vector_auto_populated(db_session):
    """Verify the DB trigger populates search_vector on INSERT."""
    repo = MemoryRepository(db_session)
    mem = await repo.store(content="Elasticsearch and PostgreSQL full-text search")

    # The search_vector should be populated by the trigger
    # We can verify by searching for a word in the content
    results = await repo.search("Elasticsearch")
    assert len(results) == 1
    assert results[0].id == mem.id
