"""Tests for src/open_agent_tag/common/session.py - AgentSessionManager.

Includes unit tests with mocked async operations and integration tests
for the singleton session management behavior.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.common.models import AgentCheckpoint, QueuedMessage
from open_agent_tag.common.session import AgentSessionManager, get_session_manager


class TestAgentSessionManagerSingleton:
    """Tests for singleton behavior."""

    def test_singleton_returns_same_instance(self):
        manager1 = AgentSessionManager()
        manager2 = AgentSessionManager()
        assert manager1 is manager2

    def test_get_session_manager_returns_singleton(self):
        manager1 = get_session_manager()
        manager2 = get_session_manager()
        assert manager1 is manager2

    def test_get_session_manager_returns_agent_session_manager(self):
        manager = get_session_manager()
        assert isinstance(manager, AgentSessionManager)


class TestAgentSessionManagerActiveTasks:
    """Tests for active task tracking."""

    @pytest.mark.asyncio
    async def test_is_active_no_task(self):
        manager = AgentSessionManager()
        result = await manager.is_active("thread_123")
        assert result is False

    @pytest.mark.asyncio
    async def test_is_active_with_running_task(self):
        manager = AgentSessionManager()

        async def dummy_task():
            await asyncio.sleep(10)

        task = asyncio.create_task(dummy_task())
        manager.register_session("thread_123", task)

        try:
            result = await manager.is_active("thread_123")
            assert result is True
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            await manager.unregister_session("thread_123")

    @pytest.mark.asyncio
    async def test_is_active_with_completed_task(self):
        manager = AgentSessionManager()

        async def quick_task():
            return "done"

        task = asyncio.create_task(quick_task())
        await task

        manager.register_session("thread_completed", task)
        result = await manager.is_active("thread_completed")
        assert result is False

    @pytest.mark.asyncio
    async def test_is_active_with_cancelled_task(self):
        manager = AgentSessionManager()

        async def long_task():
            await asyncio.sleep(100)

        task = asyncio.create_task(long_task())
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        manager.register_session("thread_cancelled", task)
        result = await manager.is_active("thread_cancelled")
        assert result is False

    @pytest.mark.asyncio
    async def test_register_session(self):
        manager = AgentSessionManager()

        async def quick_task():
            await asyncio.sleep(0)
            return "done"

        task = asyncio.create_task(quick_task())
        manager.register_session("new_thread", task)
        assert "new_thread" in manager._active_tasks
        await task


class TestAgentSessionManagerMessageQueue:
    """Tests for message queue operations."""

    @pytest.mark.asyncio
    async def test_enqueue_single_message(self):
        manager = AgentSessionManager()
        msg = QueuedMessage(
            text="hello",
            user_id="U123",
            ts="123.456",
            channel="C123",
        )

        count = await manager.enqueue("thread_abc", msg)
        assert count == 1

        messages = await manager.dequeue_all("thread_abc")
        assert len(messages) == 1
        assert messages[0].text == "hello"

    @pytest.mark.asyncio
    async def test_enqueue_multiple_messages(self):
        manager = AgentSessionManager()

        for i in range(5):
            msg = QueuedMessage(
                text=f"message {i}",
                user_id="U123",
                ts=f"{i}.0",
                channel="C123",
            )
            await manager.enqueue("thread_multi", msg)

        messages = await manager.dequeue_all("thread_multi")
        assert len(messages) == 5
        assert messages[0].text == "message 0"
        assert messages[4].text == "message 4"

    @pytest.mark.asyncio
    async def test_dequeue_empty_queue(self):
        manager = AgentSessionManager()
        messages = await manager.dequeue_all("nonexistent_thread")
        assert messages == []

    @pytest.mark.asyncio
    async def test_dequeue_clears_queue(self):
        manager = AgentSessionManager()
        msg = QueuedMessage(
            text="test",
            user_id="U1",
            ts="1.0",
            channel="C1",
        )
        await manager.enqueue("thread_clear", msg)

        first_dequeue = await manager.dequeue_all("thread_clear")
        assert len(first_dequeue) == 1

        second_dequeue = await manager.dequeue_all("thread_clear")
        assert second_dequeue == []

    @pytest.mark.asyncio
    async def test_enqueue_returns_count(self):
        manager = AgentSessionManager()

        msg1 = QueuedMessage(text="1", user_id="U1", ts="1", channel="C1")
        msg2 = QueuedMessage(text="2", user_id="U1", ts="2", channel="C1")
        msg3 = QueuedMessage(text="3", user_id="U1", ts="3", channel="C1")

        assert await manager.enqueue("thread_count", msg1) == 1
        assert await manager.enqueue("thread_count", msg2) == 2
        assert await manager.enqueue("thread_count", msg3) == 3


class TestAgentSessionManagerCheckpoints:
    """Tests for checkpoint save/load operations."""

    @pytest.mark.asyncio
    async def test_save_and_load_checkpoint(self):
        manager = AgentSessionManager()
        checkpoint = AgentCheckpoint(
            messages=[{"role": "user", "content": "test"}],
            round_num=1,
            original_query="test",
        )

        await manager.save_checkpoint("thread_xyz", checkpoint)
        loaded = await manager.load_checkpoint("thread_xyz")

        assert loaded is not None
        assert loaded.messages == checkpoint.messages
        assert loaded.round_num == 1
        assert loaded.original_query == "test"

    @pytest.mark.asyncio
    async def test_load_nonexistent_checkpoint(self):
        manager = AgentSessionManager()
        loaded = await manager.load_checkpoint("nonexistent")
        assert loaded is None

    @pytest.mark.asyncio
    async def test_clear_checkpoint(self):
        manager = AgentSessionManager()
        checkpoint = AgentCheckpoint(
            messages=[],
            round_num=0,
            original_query="",
        )

        await manager.save_checkpoint("thread_clear", checkpoint)
        await manager.clear_checkpoint("thread_clear")

        loaded = await manager.load_checkpoint("thread_clear")
        assert loaded is None

    @pytest.mark.asyncio
    async def test_clear_nonexistent_checkpoint_no_error(self):
        manager = AgentSessionManager()
        await manager.clear_checkpoint("nonexistent")

    @pytest.mark.asyncio
    async def test_overwrite_checkpoint(self):
        manager = AgentSessionManager()

        cp1 = AgentCheckpoint(
            messages=[{"role": "user", "content": "first"}],
            round_num=1,
            original_query="first",
        )
        cp2 = AgentCheckpoint(
            messages=[{"role": "user", "content": "second"}],
            round_num=2,
            original_query="second",
        )

        await manager.save_checkpoint("thread_overwrite", cp1)
        await manager.save_checkpoint("thread_overwrite", cp2)

        loaded = await manager.load_checkpoint("thread_overwrite")
        assert loaded.original_query == "second"
        assert loaded.round_num == 2


class TestAgentSessionManagerUnregister:
    """Tests for session unregistration."""

    @pytest.mark.asyncio
    async def test_unregister_clears_all_data(self):
        manager = AgentSessionManager()

        task = asyncio.create_task(asyncio.sleep(0))
        manager.register_session("thread_cleanup", task)

        msg = QueuedMessage(text="queued", user_id="U1", ts="1", channel="C1")
        await manager.enqueue("thread_cleanup", msg)

        checkpoint = AgentCheckpoint(
            messages=[],
            round_num=0,
            original_query="test",
        )
        await manager.save_checkpoint("thread_cleanup", checkpoint)

        await manager.unregister_session("thread_cleanup")

        assert "thread_cleanup" not in manager._active_tasks
        # unregister_session intentionally does NOT clear queues;
        # use clear_queue() explicitly after the session loop.
        assert await manager.load_checkpoint("thread_cleanup") is None
        # Verify explicit queue cleanup works
        await manager.clear_queue("thread_cleanup")
        assert await manager.dequeue_all("thread_cleanup") == []

    @pytest.mark.asyncio
    async def test_unregister_nonexistent_no_error(self):
        manager = AgentSessionManager()
        await manager.unregister_session("nonexistent_thread")


class TestAgentSessionManagerConcurrency:
    """Tests for concurrent access patterns."""

    @pytest.mark.asyncio
    async def test_concurrent_enqueue(self):
        manager = AgentSessionManager()

        async def enqueue_n(n: int):
            msg = QueuedMessage(
                text=f"msg_{n}",
                user_id="U1",
                ts=f"{n}",
                channel="C1",
            )
            await manager.enqueue("thread_concurrent", msg)

        await asyncio.gather(*[enqueue_n(i) for i in range(10)])

        messages = await manager.dequeue_all("thread_concurrent")
        assert len(messages) == 10

    @pytest.mark.asyncio
    async def test_concurrent_save_load_checkpoint(self):
        manager = AgentSessionManager()

        async def save_cp(n: int):
            cp = AgentCheckpoint(
                messages=[],
                round_num=n,
                original_query=f"query_{n}",
            )
            await manager.save_checkpoint(f"thread_cp_{n}", cp)

        async def load_cp(n: int):
            return await manager.load_checkpoint(f"thread_cp_{n}")

        await asyncio.gather(*[save_cp(i) for i in range(5)])

        results = await asyncio.gather(*[load_cp(i) for i in range(5)])

        for i, result in enumerate(results):
            assert result is not None
            assert result.round_num == i


class TestAgentSessionManagerIntegration:
    """Integration tests simulating real usage patterns."""

    @pytest.mark.asyncio
    async def test_full_session_lifecycle(self):
        manager = AgentSessionManager()
        thread_ts = "lifecycle_thread"

        task = asyncio.create_task(asyncio.sleep(10))
        manager.register_session(thread_ts, task)

        assert await manager.is_active(thread_ts)

        msg = QueuedMessage(
            text="initial query",
            user_id="U123",
            ts="100.0",
            channel="C456",
        )
        await manager.enqueue(thread_ts, msg)

        checkpoint = AgentCheckpoint(
            messages=[{"role": "user", "content": "initial query"}],
            round_num=1,
            original_query="initial query",
        )
        await manager.save_checkpoint(thread_ts, checkpoint)

        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        assert not await manager.is_active(thread_ts)

        loaded_cp = await manager.load_checkpoint(thread_ts)
        assert loaded_cp is not None

        queued = await manager.dequeue_all(thread_ts)
        assert len(queued) == 1

        await manager.unregister_session(thread_ts)
        assert await manager.load_checkpoint(thread_ts) is None

    @pytest.mark.asyncio
    async def test_message_queue_ordering(self):
        manager = AgentSessionManager()
        thread_ts = "ordered_thread"

        timestamps = []
        for i in range(5):
            msg = QueuedMessage(
                text=f"message_{i}",
                user_id="U1",
                ts=f"100.{i}",
                channel="C1",
                received_at=datetime(2025, 1, 15, 12, 0, i),
            )
            timestamps.append(datetime(2025, 1, 15, 12, 0, i))
            await manager.enqueue(thread_ts, msg)

        messages = await manager.dequeue_all(thread_ts)

        for i, msg in enumerate(messages):
            assert msg.received_at == timestamps[i]
