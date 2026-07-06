"""Integration tests for MemoryRepository — user-scoped, PostgreSQL FTS."""

from __future__ import annotations

import pytest

from open_agent_tag.db.repositories.memory_repo import MemoryRepository

pytestmark = pytest.mark.asyncio


async def test_store_memory(db_session, user_factory):
    user = await user_factory()
    repo = MemoryRepository(db_session)
    mem = await repo.store(
        content="Python is a programming language",
        user_id=user.id,
        category="tech",
        source="test",
    )

    assert mem.id is not None
    assert mem.content == "Python is a programming language"
    assert mem.category == "tech"
    assert mem.access_count == 0
    assert mem.user_id == user.id


async def test_store_requires_user_id(db_session):
    """user_id is mandatory — TypeError if omitted."""
    repo = MemoryRepository(db_session)
    with pytest.raises(TypeError):
        await repo.store(content="should fail")


async def test_full_text_search(db_session, user_factory):
    user = await user_factory()
    repo = MemoryRepository(db_session)

    await repo.store(content="PostgreSQL is a relational database system", user_id=user.id)
    await repo.store(content="Redis is an in-memory key-value store", user_id=user.id)
    await repo.store(content="Python web frameworks include Django and Flask", user_id=user.id)

    results = await repo.search("database", user_id=user.id)
    assert len(results) >= 1
    assert any("PostgreSQL" in m.content for m in results)


async def test_search_user_scoped_only(db_session, user_factory):
    """Each user only sees their own memories — no global pool."""
    user1 = await user_factory()
    user2 = await user_factory()
    repo = MemoryRepository(db_session)

    await repo.store(
        content="User1 prefers blue deployment strategy",
        user_id=user1.id,
    )
    await repo.store(
        content="User2 deployment uses canary releases",
        user_id=user2.id,
    )

    # User1 search: should see ONLY user1's memories
    results = await repo.search("deployment", user_id=user1.id)
    contents = [m.content for m in results]
    assert any("User1" in c for c in contents)
    assert not any("User2" in c for c in contents)

    # User2 search: should see ONLY user2's memories
    results = await repo.search("deployment", user_id=user2.id)
    contents = [m.content for m in results]
    assert any("User2" in c for c in contents)
    assert not any("User1" in c for c in contents)


async def test_search_no_results(db_session, user_factory):
    user = await user_factory()
    repo = MemoryRepository(db_session)
    await repo.store(content="Completely unrelated text about cooking", user_id=user.id)

    results = await repo.search("quantum physics entanglement", user_id=user.id)
    assert len(results) == 0


async def test_increment_access(db_session, user_factory):
    user = await user_factory()
    repo = MemoryRepository(db_session)
    mem = await repo.store(content="Some useful knowledge", user_id=user.id)
    assert mem.access_count == 0

    await repo.increment_access(mem.id)

    refreshed = await db_session.get(type(mem), mem.id)
    assert refreshed.access_count == 1


async def test_increment_access_not_found(db_session):
    repo = MemoryRepository(db_session)
    with pytest.raises(ValueError, match="not found"):
        await repo.increment_access(999999999)


async def test_search_vector_auto_populated(db_session, user_factory):
    """Verify the DB trigger populates search_vector on INSERT."""
    user = await user_factory()
    repo = MemoryRepository(db_session)
    mem = await repo.store(
        content="Elasticsearch and PostgreSQL full-text search",
        user_id=user.id,
    )

    results = await repo.search("Elasticsearch", user_id=user.id)
    assert len(results) == 1
    assert results[0].id == mem.id
