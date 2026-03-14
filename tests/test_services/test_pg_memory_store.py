"""Integration tests for PostgresMemoryStore — user-scoped memory service."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from strike.services.memory.pg_store import PostgresMemoryStore

pytestmark = pytest.mark.asyncio


@pytest.fixture
def memory_store(test_engine) -> PostgresMemoryStore:
    """Create a PostgresMemoryStore backed by the test engine."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    return PostgresMemoryStore(factory)


async def test_store_returns_structured_dict(memory_store, db_session, user_factory):
    user = await user_factory()
    # Commit the user so the memory_store's separate session can see it
    await db_session.commit()

    result = await memory_store.store(
        content="Python is a great language",
        user_id=user.id,
        category="tech",
        source="test",
    )

    assert isinstance(result, dict)
    assert result["content"] == "Python is a great language"
    assert result["category"] == "tech"
    assert result["source"] == "test"
    assert result["id"] is not None
    assert result["access_count"] == 0
    assert result["created_at"] is not None


async def test_search_returns_structured_list(memory_store, db_session, user_factory):
    user = await user_factory()
    await db_session.commit()

    await memory_store.store(
        content="PostgreSQL supports full text search",
        user_id=user.id,
        category="database",
        source="test",
    )

    results = await memory_store.search("full text search", user_id=user.id)

    assert isinstance(results, list)
    assert len(results) >= 1
    assert isinstance(results[0], dict)
    assert "PostgreSQL" in results[0]["content"]


async def test_search_user_isolation(memory_store, db_session, user_factory):
    """Users can only search their own memories."""
    user1 = await user_factory()
    user2 = await user_factory()
    await db_session.commit()

    await memory_store.store(
        content="User1 secret deployment procedure",
        user_id=user1.id,
        category="ops",
        source="test",
    )
    await memory_store.store(
        content="User2 deployment uses blue-green",
        user_id=user2.id,
        category="ops",
        source="test",
    )

    # User1 only sees their own
    results = await memory_store.search("deployment", user_id=user1.id)
    assert len(results) == 1
    assert "User1" in results[0]["content"]

    # User2 only sees their own
    results = await memory_store.search("deployment", user_id=user2.id)
    assert len(results) == 1
    assert "User2" in results[0]["content"]


async def test_search_no_results(memory_store, db_session, user_factory):
    user = await user_factory()
    await db_session.commit()

    await memory_store.store(
        content="This is about cooking pasta",
        user_id=user.id,
        category="food",
        source="test",
    )

    results = await memory_store.search("quantum physics", user_id=user.id)
    assert results == []


async def test_search_increments_access_count(memory_store, db_session, user_factory):
    user = await user_factory()
    await db_session.commit()

    stored = await memory_store.store(
        content="Important deployment configuration",
        user_id=user.id,
        category="ops",
        source="test",
    )

    # Search (which triggers increment)
    await memory_store.search("deployment", user_id=user.id)

    # Search again and check access_count is incremented
    results = await memory_store.search("deployment", user_id=user.id)
    assert len(results) == 1
    # After 2 searches, access_count should be 2
    assert results[0]["access_count"] == 2
