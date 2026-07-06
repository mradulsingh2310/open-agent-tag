"""Tests for PostgresSessionStore — replaces old SQLite SessionStore tests.

These tests use the testcontainer PostgreSQL database. Because PostgresSessionStore
creates its own sessions (independent of the test transaction), conversations must
be committed for FK constraints to be satisfied.

NOTE: These tests may leave data in the test DB since they commit outside
the transactional fixture. The testcontainer is disposable, so this is fine.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from open_agent_tag.db.models.enums import ConversationSource
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore

pytestmark = pytest.mark.asyncio


@pytest.fixture
def pg_session_store(test_engine):
    """Create a PostgresSessionStore using the test engine."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    return PostgresSessionStore(factory)


@pytest.fixture
def committed_session_factory(test_engine):
    """Session factory that auto-commits (for creating FK-referenced rows)."""
    return async_sessionmaker(test_engine, expire_on_commit=False)


async def _create_conversation(session_factory, source=ConversationSource.WEB):
    """Create a user + conversation with a real commit (visible to other sessions)."""
    from open_agent_tag.db.repositories.user_repo import UserRepository

    async with session_factory() as session:
        user_repo = UserRepository(session)
        import time

        email = f"test_{int(time.time() * 1000000)}@example.com"
        user = await user_repo.create(email=email)
        conv_repo = ConversationRepository(session)
        conv = await conv_repo.create(owner_id=user.id, source=source)
        await session.commit()
        return conv.id


class TestPostgresSessionStoreBasic:
    """Basic CRUD operations."""

    async def test_upsert_and_lookup_by_conversation_id(
        self, pg_session_store, committed_session_factory
    ):
        conv_id = await _create_conversation(committed_session_factory)

        await pg_session_store.upsert(
            conversation_id=conv_id,
            sdk_session_id="sdk-abc-123",
            worktree_path="/tmp/wt/1234",
            model="claude-sonnet-4-6",
            plan_mode=False,
            can_code=True,
        )

        record = await pg_session_store.lookup_by_conversation_id(conv_id)
        assert record is not None
        assert record.conversation_id == conv_id
        assert record.sdk_session_id == "sdk-abc-123"
        assert record.worktree_path == "/tmp/wt/1234"
        assert record.model == "claude-sonnet-4-6"
        assert record.plan_mode is False
        assert record.can_code is True

    async def test_upsert_and_lookup_by_thread_ts(
        self, pg_session_store, committed_session_factory
    ):
        conv_id = await _create_conversation(
            committed_session_factory, source=ConversationSource.SLACK
        )

        await pg_session_store.upsert(
            conversation_id=conv_id,
            sdk_session_id="sdk-slack-1",
            thread_ts="1710000000.000100",
        )

        record = await pg_session_store.lookup_by_thread_ts("1710000000.000100")
        assert record is not None
        assert record.sdk_session_id == "sdk-slack-1"
        assert record.thread_ts == "1710000000.000100"

    async def test_lookup_missing(self, pg_session_store):
        record = await pg_session_store.lookup_by_conversation_id(999999999)
        assert record is None

        record = await pg_session_store.lookup_by_thread_ts("nonexistent")
        assert record is None

    async def test_upsert_updates_existing(self, pg_session_store, committed_session_factory):
        conv_id = await _create_conversation(committed_session_factory)

        await pg_session_store.upsert(
            conversation_id=conv_id,
            sdk_session_id="sdk-old",
        )

        await pg_session_store.upsert(
            conversation_id=conv_id,
            sdk_session_id="sdk-new",
            model="opus",
        )

        record = await pg_session_store.lookup_by_conversation_id(conv_id)
        assert record.sdk_session_id == "sdk-new"
        assert record.model == "opus"
