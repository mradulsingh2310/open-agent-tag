"""Tests for strike/handlers/stream_manager.py — Slack streaming message manager."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from strike.handlers.stream_manager import StreamSession, current_stream


class TestStreamSession:
    """Tests for StreamSession lifecycle."""

    def _make_client(self, ts: str = "1503435956.000247") -> AsyncMock:
        client = AsyncMock()
        client.chat_startStream.return_value = {"ok": True, "channel": "C123", "ts": ts}
        return client

    @pytest.mark.asyncio
    async def test_start_success(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")

        result = await session.start("timeline")

        assert result is True
        assert session.is_active is True
        client.chat_startStream.assert_awaited_once_with(
            channel="C123",
            thread_ts="ts123",
            task_display_mode="timeline",
        )

    @pytest.mark.asyncio
    async def test_start_no_stream_id(self):
        client = AsyncMock()
        client.chat_startStream.return_value = {}
        session = StreamSession(client, "C123", "ts123")

        result = await session.start()

        assert result is False
        assert session.is_active is False

    @pytest.mark.asyncio
    async def test_start_attribute_error_fallback(self):
        """AttributeError (missing API method) returns False gracefully."""
        client = MagicMock()
        del client.chat_startStream  # simulate missing method
        session = StreamSession(client, "C123", "ts123")

        result = await session.start()

        assert result is False
        assert session.is_active is False

    @pytest.mark.asyncio
    async def test_start_exception_fallback(self):
        client = AsyncMock()
        client.chat_startStream.side_effect = Exception("API error")
        session = StreamSession(client, "C123", "ts123")

        result = await session.start()

        assert result is False

    @pytest.mark.asyncio
    async def test_append_text(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.append_text("Hello world")

        client.chat_appendStream.assert_awaited_once_with(
            ts="1503435956.000247",
            channel="C123",
            chunks=[{"type": "markdown_text", "body": "Hello world"}],
        )

    @pytest.mark.asyncio
    async def test_append_text_noop_when_not_active(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        # Don't start

        await session.append_text("Hello")

        client.chat_appendStream.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_append_task_in_progress(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.append_task("tool_1", "Searching code...", "in_progress")

        client.chat_appendStream.assert_awaited()
        call_kwargs = client.chat_appendStream.call_args.kwargs
        chunk = call_kwargs["chunks"][0]
        assert chunk["type"] == "task_update"
        assert chunk["task_id"] == "tool_1"
        assert chunk["title"] == "Searching code..."
        assert chunk["status"] == "in_progress"

    @pytest.mark.asyncio
    async def test_append_task_with_details(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.append_task("t1", "Reading file", "complete", details="50 lines")

        chunk = client.chat_appendStream.call_args.kwargs["chunks"][0]
        assert chunk["body"] == "50 lines"
        assert chunk["status"] == "complete"

    @pytest.mark.asyncio
    async def test_append_task_error_swallowed(self):
        client = self._make_client()
        client.chat_appendStream.side_effect = Exception("network error")
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        # Should not raise
        await session.append_task("t1", "Search", "in_progress")

    @pytest.mark.asyncio
    async def test_stop(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.stop()

        assert session.is_active is False
        client.chat_stopStream.assert_awaited_once_with(
            ts="1503435956.000247",
            channel="C123",
        )

    @pytest.mark.asyncio
    async def test_stop_idempotent(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.stop()
        await session.stop()

        # Only called once
        assert client.chat_stopStream.await_count == 1

    @pytest.mark.asyncio
    async def test_stop_noop_when_never_started(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")

        await session.stop()

        client.chat_stopStream.assert_not_awaited()


class TestCurrentStreamContextVar:
    """Tests for the current_stream ContextVar."""

    def test_default_is_none(self):
        assert current_stream.get(None) is None

    def test_set_and_get(self):
        client = AsyncMock()
        session = StreamSession(client, "C123", "ts123")
        token = current_stream.set(session)

        assert current_stream.get() is session

        current_stream.reset(token)

    def test_reset_to_none(self):
        token = current_stream.set(None)
        assert current_stream.get(None) is None
        current_stream.reset(token)
