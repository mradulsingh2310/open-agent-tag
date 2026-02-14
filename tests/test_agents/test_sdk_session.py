"""Tests for strike/agents/sdk_session.py - SDKSession and SDKSessionManager.

Includes unit tests with mocked Claude SDK client and integration tests
for session lifecycle management.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from strike.common.flags import MessageFlags


class TestSDKSession:
    """Tests for the SDKSession dataclass."""

    def test_basic_creation(self):
        from strike.agents.sdk_session import SDKSession

        mock_client = MagicMock()
        session = SDKSession(
            thread_ts="123456.789",
            client=mock_client,
        )

        assert session.thread_ts == "123456.789"
        assert session.client is mock_client
        assert session.plan_mode is False
        assert session.model_override is None
        assert session.total_input_tokens == 0
        assert session.total_output_tokens == 0
        assert session.round_count == 0

    def test_with_plan_mode(self):
        from strike.agents.sdk_session import SDKSession

        session = SDKSession(
            thread_ts="thread_1",
            client=MagicMock(),
            plan_mode=True,
        )
        assert session.plan_mode is True

    def test_with_model_override(self):
        from strike.agents.sdk_session import SDKSession

        session = SDKSession(
            thread_ts="thread_1",
            client=MagicMock(),
            model_override="claude-opus-4-6",
        )
        assert session.model_override == "claude-opus-4-6"

    def test_touch_updates_last_activity(self):
        from strike.agents.sdk_session import SDKSession

        session = SDKSession(
            thread_ts="thread_1",
            client=MagicMock(),
        )
        old_activity = session.last_activity
        time.sleep(0.01)
        session.touch()
        assert session.last_activity > old_activity

    def test_record_usage(self):
        from strike.agents.sdk_session import SDKSession

        session = SDKSession(
            thread_ts="thread_1",
            client=MagicMock(),
        )

        session.record_usage(100, 50)
        assert session.total_input_tokens == 100
        assert session.total_output_tokens == 50
        assert session.round_count == 1

        session.record_usage(200, 100)
        assert session.total_input_tokens == 300
        assert session.total_output_tokens == 150
        assert session.round_count == 2


class TestSDKSessionManager:
    """Tests for SDKSessionManager."""

    @pytest.fixture
    def manager(self):
        from strike.agents.sdk_session import SDKSessionManager

        return SDKSessionManager()

    @pytest.fixture
    def mock_client(self):
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.query = AsyncMock()
        client.receive_response = AsyncMock(return_value=[])
        return client

    @pytest.fixture
    def mock_options_factory(self, mock_client):
        def factory():
            options = MagicMock()
            return options

        return factory

    def test_active_count_empty(self, manager):
        assert manager.active_count() == 0

    @pytest.mark.asyncio
    async def test_get_or_create_new_session(self, manager, mock_client):
        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            session = await manager.get_or_create(
                "thread_new",
                flags,
                lambda: MagicMock(),
            )

        assert session is not None
        assert session.thread_ts == "thread_new"
        assert manager.active_count() == 1
        mock_client.__aenter__.assert_called_once()

        await manager.cancel("thread_new")

    @pytest.mark.asyncio
    async def test_get_or_create_existing_session(self, manager, mock_client):
        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            session1 = await manager.get_or_create(
                "thread_existing",
                flags,
                lambda: MagicMock(),
            )
            session1.plan_mode = True

            session2 = await manager.get_or_create(
                "thread_existing",
                flags,
                lambda: MagicMock(),
            )

        assert session1 is session2
        assert session2.plan_mode is True
        assert manager.active_count() == 1

        await manager.cancel("thread_existing")

    @pytest.mark.asyncio
    async def test_get_or_create_with_plan_mode(self, manager, mock_client):
        flags = MessageFlags(plan_mode=True)

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            session = await manager.get_or_create(
                "thread_plan",
                flags,
                lambda: MagicMock(),
            )

        assert session.plan_mode is True

        await manager.cancel("thread_plan")

    @pytest.mark.asyncio
    async def test_get_or_create_with_model_override(self, manager, mock_client):
        flags = MessageFlags(model="sonnet")

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            session = await manager.get_or_create(
                "thread_model",
                flags,
                lambda: MagicMock(),
            )

        assert session.model_override == "sonnet"

        await manager.cancel("thread_model")

    @pytest.mark.asyncio
    async def test_cancel_session(self, manager, mock_client):
        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            await manager.get_or_create(
                "thread_cancel",
                flags,
                lambda: MagicMock(),
            )

        assert manager.active_count() == 1

        await manager.cancel("thread_cancel")

        assert manager.active_count() == 0
        mock_client.__aexit__.assert_called_once()

    @pytest.mark.asyncio
    async def test_cancel_nonexistent_session(self, manager):
        await manager.cancel("nonexistent_thread")

    @pytest.mark.asyncio
    async def test_cancel_handles_client_error(self, manager):
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(side_effect=RuntimeError("exit error"))

        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            await manager.get_or_create(
                "thread_error",
                flags,
                lambda: MagicMock(),
            )

        await manager.cancel("thread_error")
        assert manager.active_count() == 0

    @pytest.mark.asyncio
    async def test_send_message(self, manager, mock_client):
        from claude_agent_sdk.types import AssistantMessage, TextBlock

        async def mock_receive():
            yield AssistantMessage(
                content=[TextBlock(text="Hello response")],
                model="claude-sonnet-4-5-20250929",
            )

        mock_client.receive_response = mock_receive

        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            await manager.get_or_create(
                "thread_send",
                flags,
                lambda: MagicMock(),
            )

            messages = []
            async for msg in manager.send_message("thread_send", "Hello"):
                messages.append(msg)

            assert len(messages) == 1
            mock_client.query.assert_called_once_with("Hello")

        await manager.cancel("thread_send")

    @pytest.mark.asyncio
    async def test_send_message_nonexistent_session(self, manager):
        with pytest.raises(KeyError, match="No active session"):
            async for _ in manager.send_message("nonexistent", "message"):
                pass

    @pytest.mark.asyncio
    async def test_cleanup_idle_sessions(self, manager):
        mock_client1 = MagicMock()
        mock_client1.__aenter__ = AsyncMock(return_value=mock_client1)
        mock_client1.__aexit__ = AsyncMock(return_value=None)

        mock_client2 = MagicMock()
        mock_client2.__aenter__ = AsyncMock(return_value=mock_client2)
        mock_client2.__aexit__ = AsyncMock(return_value=None)

        flags = MessageFlags()

        with patch("strike.agents.sdk_session.ClaudeSDKClient") as MockClient:
            MockClient.side_effect = [mock_client1, mock_client2]

            await manager.get_or_create("thread_idle_1", flags, lambda: MagicMock())
            await manager.get_or_create("thread_idle_2", flags, lambda: MagicMock())

        assert manager.active_count() == 2

        session = manager.get_session("thread_idle_1")
        session.last_activity = time.time() - 7200

        removed = await manager.cleanup_idle(ttl_seconds=3600)

        assert removed == 1
        assert manager.active_count() == 1
        assert manager.get_session("thread_idle_2") is not None

        await manager.cancel("thread_idle_2")

    @pytest.mark.asyncio
    async def test_cleanup_idle_no_stale_sessions(self, manager, mock_client):
        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            await manager.get_or_create("thread_fresh", flags, lambda: MagicMock())

        removed = await manager.cleanup_idle(ttl_seconds=3600)
        assert removed == 0
        assert manager.active_count() == 1

        await manager.cancel("thread_fresh")

    @pytest.mark.asyncio
    async def test_close_all(self, manager):
        mock_clients = []
        for _ in range(3):
            client = MagicMock()
            client.__aenter__ = AsyncMock(return_value=client)
            client.__aexit__ = AsyncMock(return_value=None)
            mock_clients.append(client)

        flags = MessageFlags()

        with patch("strike.agents.sdk_session.ClaudeSDKClient") as MockClient:
            MockClient.side_effect = mock_clients

            for i in range(3):
                await manager.get_or_create(
                    f"thread_close_{i}", flags, lambda: MagicMock()
                )

        assert manager.active_count() == 3

        await manager.close_all()

        assert manager.active_count() == 0
        for client in mock_clients:
            client.__aexit__.assert_called_once()

    def test_get_session(self, manager, mock_client):
        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            asyncio.run(manager.get_or_create("thread_get", flags, lambda: MagicMock()))

        session = manager.get_session("thread_get")
        assert session is not None
        assert session.thread_ts == "thread_get"

        assert manager.get_session("nonexistent") is None

        asyncio.run(manager.cancel("thread_get"))


class TestSDKSessionManagerConcurrency:
    """Tests for concurrent access patterns."""

    @pytest.fixture
    def manager(self):
        from strike.agents.sdk_session import SDKSessionManager

        return SDKSessionManager()

    @pytest.mark.asyncio
    async def test_concurrent_get_or_create_same_thread(self, manager):
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            results = await asyncio.gather(
                manager.get_or_create("thread_concurrent", flags, lambda: MagicMock()),
                manager.get_or_create("thread_concurrent", flags, lambda: MagicMock()),
                manager.get_or_create("thread_concurrent", flags, lambda: MagicMock()),
            )

        assert all(r is results[0] for r in results)
        assert manager.active_count() == 1

        await manager.cancel("thread_concurrent")

    @pytest.mark.asyncio
    async def test_concurrent_get_or_create_different_threads(self, manager):
        mock_clients = []
        for _ in range(3):
            client = MagicMock()
            client.__aenter__ = AsyncMock(return_value=client)
            client.__aexit__ = AsyncMock(return_value=None)
            mock_clients.append(client)

        flags = MessageFlags()

        with patch("strike.agents.sdk_session.ClaudeSDKClient") as MockClient:
            MockClient.side_effect = mock_clients

            results = await asyncio.gather(
                manager.get_or_create("thread_1", flags, lambda: MagicMock()),
                manager.get_or_create("thread_2", flags, lambda: MagicMock()),
                manager.get_or_create("thread_3", flags, lambda: MagicMock()),
            )

        assert len(set(id(r) for r in results)) == 3
        assert manager.active_count() == 3

        await manager.close_all()


class TestSDKSessionManagerIntegration:
    """Integration tests for SDKSessionManager."""

    @pytest.fixture
    def manager(self):
        from strike.agents.sdk_session import SDKSessionManager

        return SDKSessionManager()

    @pytest.mark.asyncio
    async def test_full_session_lifecycle(self, manager):
        from claude_agent_sdk.types import AssistantMessage, TextBlock

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        mock_client.query = AsyncMock()

        async def mock_receive_1():
            yield AssistantMessage(
                content=[TextBlock(text="Response 1")],
                model="claude-sonnet-4-5-20250929",
            )

        async def mock_receive_2():
            yield AssistantMessage(
                content=[TextBlock(text="Response 2")],
                model="claude-sonnet-4-5-20250929",
            )

        mock_client.receive_response = mock_receive_1

        flags = MessageFlags(plan_mode=True, model="sonnet")

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            session = await manager.get_or_create(
                "thread_lifecycle",
                flags,
                lambda: MagicMock(),
            )

            assert session.plan_mode is True
            assert session.model_override == "sonnet"

            messages = []
            async for msg in manager.send_message("thread_lifecycle", "Query 1"):
                messages.append(msg)
            assert len(messages) == 1

            session.plan_mode = False

            mock_client.receive_response = mock_receive_2
            messages = []
            async for msg in manager.send_message("thread_lifecycle", "Query 2"):
                messages.append(msg)
            assert len(messages) == 1

            assert manager.active_count() == 1

            await manager.cancel("thread_lifecycle")

            assert manager.active_count() == 0
            assert manager.get_session("thread_lifecycle") is None

    @pytest.mark.asyncio
    async def test_session_touch_on_access(self, manager):
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            session = await manager.get_or_create(
                "thread_touch",
                flags,
                lambda: MagicMock(),
            )
            initial_activity = session.last_activity

            await asyncio.sleep(0.01)

            await manager.get_or_create(
                "thread_touch",
                flags,
                lambda: MagicMock(),
            )

            assert session.last_activity > initial_activity

        await manager.cancel("thread_touch")

    @pytest.mark.asyncio
    async def test_options_factory_called_outside_lock(self, manager):
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        factory_called_inside_lock = []
        lock_holder = []

        original_lock_acquire = manager._lock.acquire
        original_lock_release = manager._lock.release

        async def tracked_acquire():
            await original_lock_acquire()
            lock_holder.append("acquired")

        def tracked_release():
            lock_holder.append("released")
            original_lock_release()

        manager._lock.acquire = tracked_acquire
        manager._lock.release = tracked_release

        def factory():
            factory_called_inside_lock.append(
                bool(lock_holder and lock_holder[-1] == "acquired")
            )
            return MagicMock()

        flags = MessageFlags()

        with patch(
            "strike.agents.sdk_session.ClaudeSDKClient", return_value=mock_client
        ):
            await manager.get_or_create("thread_factory", flags, factory)

        await manager.cancel("thread_factory")
