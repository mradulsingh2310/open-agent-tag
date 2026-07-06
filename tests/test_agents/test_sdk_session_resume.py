"""Tests for persistent session resume — PostgreSQL-backed resume in SDKSessionManager.

NOTE: These tests need rewriting for PostgresSessionStore. Temporarily
using a mock that implements the same interface.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.common.flags import MessageFlags
from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore, SessionRecord


async def _make_store(tmp_path):
    """Create a mock PostgresSessionStore for unit tests."""
    store = MagicMock(spec=PostgresSessionStore)
    by_thread: dict[str, SessionRecord] = {}
    by_conversation: dict[int, SessionRecord] = {}

    async def _upsert(**kwargs):
        record = SessionRecord(
            conversation_id=kwargs.get("conversation_id", 0),
            sdk_session_id=kwargs["sdk_session_id"],
            thread_ts=kwargs.get("thread_ts"),
            worktree_path=kwargs.get("worktree_path"),
            model=kwargs.get("model"),
            plan_mode=kwargs.get("plan_mode", False),
            can_code=kwargs.get("can_code", True),
        )
        if record.thread_ts is not None:
            by_thread[record.thread_ts] = record
        by_conversation[record.conversation_id] = record

    async def _lookup_by_thread_ts(thread_ts: str):
        return by_thread.get(thread_ts)

    async def _lookup_by_conversation_id(conversation_id: int):
        return by_conversation.get(conversation_id)

    store.lookup_by_thread_ts = AsyncMock(side_effect=_lookup_by_thread_ts)
    store.lookup_by_conversation_id = AsyncMock(side_effect=_lookup_by_conversation_id)
    store.upsert = AsyncMock(side_effect=_upsert)
    store.cleanup = AsyncMock(return_value=0)
    store.close = AsyncMock()
    return store


def _make_mock_client():
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.query = AsyncMock()
    client.receive_response = AsyncMock(return_value=[])
    return client


class TestResumeFromDB:
    """Tests for resuming sessions from SQLite when in-memory cache is empty."""

    @pytest.mark.asyncio
    async def test_resume_from_db_on_cache_miss(self, tmp_path):
        """When thread not in _sessions but exists in DB, resume with sdk_session_id."""
        from open_agent_tag.agents.sdk_session import SDKSessionManager

        store = await _make_store(tmp_path)
        await store.upsert(
            thread_ts="thread_resume",
            channel="C001",
            sdk_session_id="cli-session-abc",
        )

        manager = SDKSessionManager(session_store=store)
        mock_client = _make_mock_client()
        captured_options = []

        def factory():
            opts = MagicMock()
            captured_options.append(opts)
            return opts

        with patch("open_agent_tag.agents.sdk_session.OpenAgentTagSDKClient", return_value=mock_client):
            session = await manager.get_or_create(
                "thread_resume",
                MessageFlags(),
                factory,
            )

        assert session is not None
        assert len(captured_options) == 1
        assert captured_options[0].resume == "cli-session-abc"

        await manager.cancel("thread_resume")
        await store.close()

    @pytest.mark.asyncio
    async def test_no_resume_when_db_empty(self, tmp_path):
        """When thread not in _sessions and not in DB, create fresh (no resume)."""
        from open_agent_tag.agents.sdk_session import SDKSessionManager

        store = await _make_store(tmp_path)
        manager = SDKSessionManager(session_store=store)
        mock_client = _make_mock_client()
        captured_options = []

        def factory():
            opts = MagicMock(spec=[])  # no resume attr by default
            captured_options.append(opts)
            return opts

        with patch("open_agent_tag.agents.sdk_session.OpenAgentTagSDKClient", return_value=mock_client):
            session = await manager.get_or_create(
                "thread_fresh",
                MessageFlags(),
                factory,
            )

        assert session is not None
        assert len(captured_options) == 1
        # resume should NOT have been set
        assert not hasattr(captured_options[0], "resume")

        await manager.cancel("thread_fresh")
        await store.close()

    @pytest.mark.asyncio
    async def test_in_memory_hit_skips_db(self, tmp_path):
        """When session exists in _sessions, DB is not queried."""
        from open_agent_tag.agents.sdk_session import SDKSessionManager

        store = await _make_store(tmp_path)
        manager = SDKSessionManager(session_store=store)
        mock_client = _make_mock_client()

        with patch("open_agent_tag.agents.sdk_session.OpenAgentTagSDKClient", return_value=mock_client):
            session1 = await manager.get_or_create(
                "thread_hit",
                MessageFlags(),
                lambda: MagicMock(),
            )
            session2 = await manager.get_or_create(
                "thread_hit",
                MessageFlags(),
                lambda: MagicMock(),
            )

        assert session1 is session2

        await manager.cancel("thread_hit")
        await store.close()

    @pytest.mark.asyncio
    async def test_no_store_no_resume(self):
        """When no SessionStore is provided, cache miss creates fresh session."""
        from open_agent_tag.agents.sdk_session import SDKSessionManager

        manager = SDKSessionManager()  # no store
        mock_client = _make_mock_client()
        captured_options = []

        def factory():
            opts = MagicMock(spec=[])
            captured_options.append(opts)
            return opts

        with patch("open_agent_tag.agents.sdk_session.OpenAgentTagSDKClient", return_value=mock_client):
            await manager.get_or_create(
                "thread_nostore",
                MessageFlags(),
                factory,
            )

        assert not hasattr(captured_options[0], "resume")

        await manager.cancel("thread_nostore")


class TestModelSwitchResume:
    """Tests that model-switching uses sdk_session_id for resume."""

    @pytest.mark.asyncio
    async def test_model_switch_uses_sdk_session_id(self):
        """When sdk_session_id is set, model switch should use it for resume."""
        from open_agent_tag.agents.sdk_session import SDKSessionManager

        manager = SDKSessionManager()
        old_client = _make_mock_client()
        new_client = _make_mock_client()

        captured_options = []

        def factory():
            opts = MagicMock()
            captured_options.append(opts)
            return opts

        with patch("open_agent_tag.agents.sdk_session.OpenAgentTagSDKClient") as MockClient:
            MockClient.side_effect = [old_client, new_client]

            session_v1 = await manager.get_or_create(
                "thread_switch",
                MessageFlags(model="sonnet"),
                factory,
            )
            # Simulate ResultMessage setting the CLI's session ID
            session_v1.sdk_session_id = "cli-real-session-id"

            session_v2 = await manager.get_or_create(
                "thread_switch",
                MessageFlags(model="opus"),
                factory,
            )

        # The resume should use the CLI session ID, not Open Agent Tag's internal UUID
        assert captured_options[1].resume == "cli-real-session-id"
        # And it should carry over
        assert session_v2.sdk_session_id == "cli-real-session-id"

        await manager.cancel("thread_switch")

    @pytest.mark.asyncio
    async def test_model_switch_no_resume_when_sdk_session_id_missing(self):
        """When sdk_session_id is None, no resume is set (fresh start)."""
        from open_agent_tag.agents.sdk_session import SDKSessionManager

        manager = SDKSessionManager()
        old_client = _make_mock_client()
        new_client = _make_mock_client()

        captured_options = []

        def factory():
            opts = MagicMock(spec=[])  # no resume attr by default
            captured_options.append(opts)
            return opts

        with patch("open_agent_tag.agents.sdk_session.OpenAgentTagSDKClient") as MockClient:
            MockClient.side_effect = [old_client, new_client]

            await manager.get_or_create(
                "thread_fallback",
                MessageFlags(model="sonnet"),
                factory,
            )
            # sdk_session_id is None (no ResultMessage yet)

            await manager.get_or_create(
                "thread_fallback",
                MessageFlags(model="opus"),
                factory,
            )

        # No resume should be set since sdk_session_id was never captured
        assert not hasattr(captured_options[1], "resume")

        await manager.cancel("thread_fallback")


class TestEvictDead:
    """Tests for evicting dead subprocess sessions."""

    @pytest.mark.asyncio
    async def test_evict_dead_removes_session(self):
        from open_agent_tag.agents.sdk_session import SDKSessionManager

        manager = SDKSessionManager()
        mock_client = _make_mock_client()

        with patch("open_agent_tag.agents.sdk_session.OpenAgentTagSDKClient", return_value=mock_client):
            await manager.get_or_create(
                "thread_dead",
                MessageFlags(),
                lambda: MagicMock(),
            )

        assert manager.active_count() == 1
        await manager.evict_dead("thread_dead")
        assert manager.active_count() == 0

    @pytest.mark.asyncio
    async def test_evict_dead_nonexistent_is_noop(self):
        from open_agent_tag.agents.sdk_session import SDKSessionManager

        manager = SDKSessionManager()
        await manager.evict_dead("nonexistent")
        assert manager.active_count() == 0

    @pytest.mark.asyncio
    async def test_evict_then_resume_from_db(self, tmp_path):
        """After evicting a dead session, next get_or_create resumes from DB."""
        from open_agent_tag.agents.sdk_session import SDKSessionManager

        store = await _make_store(tmp_path)
        await store.upsert(
            thread_ts="thread_recover",
            channel="C001",
            sdk_session_id="cli-session-xyz",
        )

        manager = SDKSessionManager(session_store=store)
        mock_client = _make_mock_client()
        captured_options = []

        def factory():
            opts = MagicMock()
            captured_options.append(opts)
            return opts

        with patch("open_agent_tag.agents.sdk_session.OpenAgentTagSDKClient") as MockClient:
            MockClient.return_value = mock_client

            # First: create a session
            await manager.get_or_create(
                "thread_recover",
                MessageFlags(),
                factory,
            )

            # Simulate subprocess death
            await manager.evict_dead("thread_recover")
            assert manager.active_count() == 0

            # Next get_or_create should resume from DB
            await manager.get_or_create(
                "thread_recover",
                MessageFlags(),
                factory,
            )

        # Second factory call should have resume set from DB
        assert captured_options[1].resume == "cli-session-xyz"

        await manager.cancel("thread_recover")
        await store.close()
