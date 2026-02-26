"""Tests for strike/services/session_store.py — SessionStore CRUD and cleanup."""

from __future__ import annotations

import time

import pytest

from strike.services.session_store import SessionStore


async def _make_store(tmp_path):
    """Helper to create and init a SessionStore."""
    db_path = tmp_path / "test_sessions.db"
    s = SessionStore(db_path)
    await s.init()
    return s


class TestSessionStoreBasic:
    """Basic CRUD operations."""

    @pytest.mark.asyncio
    async def test_upsert_and_lookup(self, tmp_path):
        store = await _make_store(tmp_path)
        await store.upsert(
            thread_ts="1234.5678",
            channel="C001",
            sdk_session_id="sdk-abc-123",
            worktree_path="/tmp/wt/1234",
            model="claude-sonnet-4-6",
            plan_mode=False,
            can_code=True,
        )

        record = await store.lookup("1234.5678")
        assert record is not None
        assert record.thread_ts == "1234.5678"
        assert record.channel == "C001"
        assert record.sdk_session_id == "sdk-abc-123"
        assert record.worktree_path == "/tmp/wt/1234"
        assert record.model == "claude-sonnet-4-6"
        assert record.plan_mode is False
        assert record.can_code is True
        assert record.created_at > 0
        assert record.last_active > 0
        await store.close()

    @pytest.mark.asyncio
    async def test_lookup_missing(self, tmp_path):
        store = await _make_store(tmp_path)
        record = await store.lookup("nonexistent")
        assert record is None
        await store.close()

    @pytest.mark.asyncio
    async def test_upsert_updates_existing(self, tmp_path):
        store = await _make_store(tmp_path)
        await store.upsert(
            thread_ts="1234.5678",
            channel="C001",
            sdk_session_id="sdk-old",
        )

        await store.upsert(
            thread_ts="1234.5678",
            channel="C001",
            sdk_session_id="sdk-new",
            model="opus",
        )

        record = await store.lookup("1234.5678")
        assert record.sdk_session_id == "sdk-new"
        assert record.model == "opus"
        await store.close()

    @pytest.mark.asyncio
    async def test_upsert_preserves_worktree_on_null(self, tmp_path):
        """If worktree_path is None on upsert, keep the existing value."""
        store = await _make_store(tmp_path)
        await store.upsert(
            thread_ts="1234.5678",
            channel="C001",
            sdk_session_id="sdk-1",
            worktree_path="/tmp/wt/original",
        )

        await store.upsert(
            thread_ts="1234.5678",
            channel="C001",
            sdk_session_id="sdk-2",
            worktree_path=None,
        )

        record = await store.lookup("1234.5678")
        assert record.worktree_path == "/tmp/wt/original"
        assert record.sdk_session_id == "sdk-2"
        await store.close()


class TestSessionStoreCleanup:
    """TTL-based cleanup."""

    @pytest.mark.asyncio
    async def test_cleanup_removes_old_records(self, tmp_path):
        store = await _make_store(tmp_path)
        await store.upsert(
            thread_ts="old-thread",
            channel="C001",
            sdk_session_id="sdk-old",
        )

        # Manually backdate the record
        await store._db.execute(
            "UPDATE sessions SET last_active = ? WHERE thread_ts = ?",
            (time.time() - 86400 * 60, "old-thread"),
        )
        await store._db.commit()

        await store.upsert(
            thread_ts="new-thread",
            channel="C001",
            sdk_session_id="sdk-new",
        )

        deleted = await store.cleanup(max_age_seconds=86400 * 30)
        assert deleted == 1

        assert await store.lookup("old-thread") is None
        assert await store.lookup("new-thread") is not None
        await store.close()

    @pytest.mark.asyncio
    async def test_cleanup_no_old_records(self, tmp_path):
        store = await _make_store(tmp_path)
        await store.upsert(
            thread_ts="fresh",
            channel="C001",
            sdk_session_id="sdk-fresh",
        )

        deleted = await store.cleanup(max_age_seconds=86400 * 30)
        assert deleted == 0
        await store.close()


class TestSessionStoreInit:
    """Initialization edge cases."""

    @pytest.mark.asyncio
    async def test_creates_parent_directories(self, tmp_path):
        db_path = tmp_path / "nested" / "dirs" / "sessions.db"
        store = SessionStore(db_path)
        await store.init()

        await store.upsert(
            thread_ts="t1",
            channel="C001",
            sdk_session_id="sdk-1",
        )
        record = await store.lookup("t1")
        assert record is not None
        await store.close()

    @pytest.mark.asyncio
    async def test_idempotent_init(self, tmp_path):
        """Calling init() twice should not error or lose data."""
        db_path = tmp_path / "sessions.db"
        store = SessionStore(db_path)
        await store.init()

        await store.upsert(
            thread_ts="t1",
            channel="C001",
            sdk_session_id="sdk-1",
        )

        # Re-init (simulates restart)
        await store.init()
        record = await store.lookup("t1")
        assert record is not None
        await store.close()
