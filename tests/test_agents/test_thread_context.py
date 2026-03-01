"""Tests for thread context prefetching in Slack handler.

This module tests the _fetch_thread_context_for_reply function and its
integration with _handle_query to ensure thread context is properly
fetched and prepended to queries when the bot is mentioned in a reply.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from strike.handlers.slack import (
    _fetch_thread_context_for_reply,
    _handle_query,
    _handle_edit,
)

BOT_ID = "U1234BOT"


class TestFetchThreadContextForReply:
    """Unit tests for _fetch_thread_context_for_reply function."""

    @pytest.fixture
    def mock_client(self):
        """Create a mock Slack client."""
        client = AsyncMock()
        return client

    @pytest.mark.asyncio
    async def test_returns_none_when_current_is_first_message(self, mock_client):
        """If current message is the first in thread, no context to fetch."""
        mock_client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "First message", "user": "U1"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "1.0", limit=10
        )

        assert result is None
        mock_client.conversations_replies.assert_called_once_with(
            channel="C123", ts="1.0", limit=100
        )

    @pytest.mark.asyncio
    async def test_fetches_single_parent_message(self, mock_client):
        """When current message is a reply with one parent message."""
        mock_client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "Parent message", "user": "U1"},
                {"ts": "2.0", "text": "Reply message", "user": "U2"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "2.0", limit=10
        )

        assert result == "<@U1>: Parent message"

    @pytest.mark.asyncio
    async def test_fetches_multiple_messages(self, mock_client):
        """Fetch last N messages before current message."""
        mock_client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "Message 1", "user": "U1"},
                {"ts": "2.0", "text": "Message 2", "user": "U2"},
                {"ts": "3.0", "text": "Message 3", "user": "U1"},
                {"ts": "4.0", "text": "Current message", "user": "U2"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "4.0", limit=10
        )

        expected = "<@U1>: Message 1\n\n<@U2>: Message 2\n\n<@U1>: Message 3"
        assert result == expected

    @pytest.mark.asyncio
    async def test_respects_limit_parameter(self, mock_client):
        """Only fetch up to 'limit' messages before current."""
        mock_client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "Old 1", "user": "U1"},
                {"ts": "2.0", "text": "Old 2", "user": "U2"},
                {"ts": "3.0", "text": "Recent 1", "user": "U1"},
                {"ts": "4.0", "text": "Recent 2", "user": "U2"},
                {"ts": "5.0", "text": "Current", "user": "U1"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "5.0", limit=2
        )

        # Should only get last 2 messages before current
        expected = "<@U1>: Recent 1\n\n<@U2>: Recent 2"
        assert result == expected

    @pytest.mark.asyncio
    async def test_skips_empty_messages(self, mock_client):
        """Messages without text should be skipped."""
        mock_client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "Valid message", "user": "U1"},
                {"ts": "2.0", "text": "", "user": "U2"},  # Empty
                {"ts": "3.0", "text": "   ", "user": "U1"},  # Whitespace only
                {"ts": "4.0", "text": "Current", "user": "U2"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "4.0", limit=10
        )

        expected = "<@U1>: Valid message"
        assert result == expected

    @pytest.mark.asyncio
    async def test_skips_plan_button_messages(self, mock_client):
        """Skip 'Do you want to implement this plan?' bot messages."""
        mock_client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "User question", "user": "U1"},
                {"ts": "2.0", "text": "Plan content", "user": BOT_ID},
                {"ts": "3.0", "text": "Do you want to implement this plan?", "bot_id": "B1"},
                {"ts": "4.0", "text": "Current reply", "user": "U1"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "4.0", limit=10
        )

        expected = "<@U1>: User question\n\n<@U1234BOT>: Plan content"
        assert result == expected

    @pytest.mark.asyncio
    async def test_skips_jam_detection_messages(self, mock_client):
        """Skip ':mag: Bug detected via Jam.dev' bot messages."""
        mock_client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "https://jam.dev/s/abc123", "user": "U1"},
                {"ts": "2.0", "text": ":mag: Bug detected via Jam.dev — investigating...", "bot_id": "B1"},
                {"ts": "3.0", "text": "Current reply", "user": "U1"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "3.0", limit=10
        )

        expected = "<@U1>: https://jam.dev/s/abc123"
        assert result == expected

    @pytest.mark.asyncio
    async def test_handles_unknown_user(self, mock_client):
        """Messages with unknown user should display as 'unknown'."""
        mock_client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "Message from unknown", "user": None},
                {"ts": "2.0", "text": "Current", "user": "U1"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "2.0", limit=10
        )

        assert result == "unknown: Message from unknown"

    @pytest.mark.asyncio
    async def test_returns_none_when_current_not_found(self, mock_client):
        """If current message ts is not in thread, return None."""
        mock_client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "Message 1", "user": "U1"},
                {"ts": "2.0", "text": "Message 2", "user": "U2"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "999.0", limit=10  # 999.0 not in messages
        )

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_on_api_error(self, mock_client):
        """Return None when API call fails."""
        mock_client.conversations_replies.side_effect = Exception("API Error")

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "2.0", limit=10
        )

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_on_empty_thread(self, mock_client):
        """Return None when thread has no messages."""
        mock_client.conversations_replies.return_value = {"messages": []}

        result = await _fetch_thread_context_for_reply(
            mock_client, "C123", "1.0", "2.0", limit=10
        )

        assert result is None


class TestHandleQueryWithThreadContext:
    """Integration tests for _handle_query with thread context prefetching."""

    @pytest.fixture
    def mock_deps(self):
        """Create mock dependencies for _handle_query."""
        say = AsyncMock()
        client = AsyncMock()
        client.chat_postMessage.return_value = {"ts": "msg_ts"}

        config = MagicMock()
        config.sandbox_enabled = False
        config.sandbox_excluded_commands = []
        config.claude_model = "claude-sonnet-4-5-20250929"

        dispatcher = MagicMock()

        return say, client, config, dispatcher

    @pytest.mark.asyncio
    @patch("strike.handlers.slack._run_session_loop", new_callable=AsyncMock)
    @patch("strike.handlers.slack._sdk_manager")
    @patch("strike.handlers.slack._mcp_server")
    async def test_parent_message_no_context_fetched(
        self, mock_mcp, mock_sdk, mock_run_loop, mock_deps
    ):
        """When ts == thread_ts (parent message), don't fetch context."""
        say, client, config, dispatcher = mock_deps
        mock_sdk.get_session.return_value = None

        await _handle_query(
            user_query="Hello bot",
            channel="C123",
            ts="1.0",  # Same as thread_ts - this is parent
            thread_ts="1.0",
            bot_user_id=BOT_ID,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
        )

        # conversations_replies should NOT be called
        client.conversations_replies.assert_not_called()

        import asyncio
        await asyncio.sleep(0)
        mock_run_loop.assert_called_once()
        # Query should NOT have thread context prefix
        call_kwargs = mock_run_loop.call_args.kwargs
        assert "**Thread Context:**" not in call_kwargs["initial_query"]

    @pytest.mark.asyncio
    @patch("strike.handlers.slack._run_session_loop", new_callable=AsyncMock)
    @patch("strike.handlers.slack._sdk_manager")
    @patch("strike.handlers.slack._mcp_server")
    async def test_reply_fetches_and_includes_context(
        self, mock_mcp, mock_sdk, mock_run_loop, mock_deps
    ):
        """When ts != thread_ts (reply), fetch context and prepend to query."""
        say, client, config, dispatcher = mock_deps
        mock_sdk.get_session.return_value = None

        client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "Bug report: app crashes", "user": "U1"},
                {"ts": "2.0", "text": "fix this", "user": "U1"},  # Current
            ]
        }

        await _handle_query(
            user_query="fix this",
            channel="C123",
            ts="2.0",  # Different from thread_ts - this is a reply
            thread_ts="1.0",
            bot_user_id=BOT_ID,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
        )

        # conversations_replies should be called
        client.conversations_replies.assert_called_once_with(
            channel="C123", ts="1.0", limit=100
        )

        import asyncio
        await asyncio.sleep(0)
        mock_run_loop.assert_called_once()

        # Query should have thread context prefix
        call_kwargs = mock_run_loop.call_args.kwargs
        assert "**Thread Context:**" in call_kwargs["initial_query"]
        assert "Bug report: app crashes" in call_kwargs["initial_query"]
        assert "**Your task:** fix this" in call_kwargs["initial_query"]

    @pytest.mark.asyncio
    @patch("strike.handlers.slack._run_session_loop", new_callable=AsyncMock)
    @patch("strike.handlers.slack._sdk_manager")
    @patch("strike.handlers.slack._mcp_server")
    async def test_reply_with_jam_url_gets_combined_context(
        self, mock_mcp, mock_sdk, mock_run_loop, mock_deps
    ):
        """Thread context + Jam URL auto-upgrade should both work together."""
        say, client, config, dispatcher = mock_deps
        mock_sdk.get_session.return_value = None

        client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "Discussion about issue", "user": "U1"},
                {"ts": "2.0", "text": "https://jam.dev/s/abc123 fix this", "user": "U1"},
            ]
        }

        await _handle_query(
            user_query="https://jam.dev/s/abc123 fix this",
            channel="C123",
            ts="2.0",
            thread_ts="1.0",
            bot_user_id=BOT_ID,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
        )

        import asyncio
        await asyncio.sleep(0)
        mock_run_loop.assert_called_once()

        # Should have both thread context AND bug-fix automation
        call_kwargs = mock_run_loop.call_args.kwargs
        assert "**Thread Context:**" in call_kwargs["initial_query"]
        assert "Discussion about issue" in call_kwargs["initial_query"]
        assert "[BUG-FIX AUTOMATION]" in call_kwargs["initial_query"]

    @pytest.mark.asyncio
    @patch("strike.handlers.slack._run_session_loop", new_callable=AsyncMock)
    @patch("strike.handlers.slack._sdk_manager")
    @patch("strike.handlers.slack._mcp_server")
    async def test_context_fetch_failure_graceful(
        self, mock_mcp, mock_sdk, mock_run_loop, mock_deps
    ):
        """If context fetch fails, query should proceed without context."""
        say, client, config, dispatcher = mock_deps
        mock_sdk.get_session.return_value = None

        client.conversations_replies.side_effect = Exception("API Error")

        await _handle_query(
            user_query="help me",
            channel="C123",
            ts="2.0",
            thread_ts="1.0",
            bot_user_id=BOT_ID,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
        )

        import asyncio
        await asyncio.sleep(0)
        mock_run_loop.assert_called_once()

        # Query should NOT have thread context prefix (fetch failed)
        call_kwargs = mock_run_loop.call_args.kwargs
        assert "**Thread Context:**" not in call_kwargs["initial_query"]
        assert call_kwargs["initial_query"] == "help me"


class TestHandleEditWithThreadContext:
    """Tests for _handle_edit with thread context."""

    @pytest.fixture
    def mock_deps(self):
        """Create mock dependencies."""
        client = AsyncMock()
        client.chat_postMessage.return_value = {"ts": "msg_ts"}

        config = MagicMock()
        dispatcher = MagicMock()

        return client, config, dispatcher

    @pytest.mark.asyncio
    @patch("strike.handlers.slack.get_session_manager")
    @patch("strike.handlers.slack._sdk_manager")
    @patch("strike.handlers.slack._mcp_server")
    async def test_edit_in_thread_fetches_context(
        self, mock_mcp, mock_sdk, mock_session_mgr, mock_deps
    ):
        """When editing a message in a thread, fetch context."""
        client, config, dispatcher = mock_deps

        mock_session_manager = AsyncMock()
        mock_session_manager.is_active.return_value = False
        mock_session_manager.update_queued.return_value = False
        mock_session_mgr.return_value = mock_session_manager

        mock_sdk.get_session.return_value = None

        client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "Original issue", "user": "U1"},
                {"ts": "2.0", "text": "Updated: @Strike help", "user": "U1"},
            ]
        }

        event = {
            "channel": "C123",
            "message": {
                "text": "<@U1234BOT> Updated: help",
                "ts": "2.0",
                "thread_ts": "1.0",
                "user": "U1",
            },
            "previous_message": {
                "text": "<@U1234BOT> help",
                "ts": "2.0",
            },
            "event_ts": "3.0",  # Within 10-min window of ts=2.0
        }

        await _handle_edit(
            event=event,
            client=client,
            bot_user_id=BOT_ID,
            config=config,
            dispatcher=dispatcher,
            repo_manager=None,
        )

        # Should call conversations_replies to get context
        client.conversations_replies.assert_called_once()

    @pytest.mark.asyncio
    @patch("strike.handlers.slack.get_session_manager")
    @patch("strike.handlers.slack._sdk_manager")
    @patch("strike.handlers.slack._mcp_server")
    async def test_edit_parent_message_no_context(
        self, mock_mcp, mock_sdk, mock_session_mgr, mock_deps
    ):
        """When editing parent message (ts == thread_ts), don't fetch context."""
        client, config, dispatcher = mock_deps

        mock_session_manager = AsyncMock()
        mock_session_manager.is_active.return_value = False
        mock_session_manager.update_queued.return_value = False
        mock_session_mgr.return_value = mock_session_manager

        mock_sdk.get_session.return_value = None

        event = {
            "channel": "C123",
            "message": {
                "text": "<@U1234BOT> Updated help",
                "ts": "1.0",
                "thread_ts": "1.0",  # Same as ts - parent message
                "user": "U1",
            },
            "previous_message": {
                "text": "<@U1234BOT> help",
                "ts": "1.0",
            },
            "event_ts": "2.0",  # Within 10-min window of ts=1.0
        }

        await _handle_edit(
            event=event,
            client=client,
            bot_user_id=BOT_ID,
            config=config,
            dispatcher=dispatcher,
            repo_manager=None,
        )

        # Should NOT call conversations_replies (parent message, ts == thread_ts)
        client.conversations_replies.assert_not_called()


class TestThreadContextEdgeCases:
    """Edge case tests for thread context handling."""

    @pytest.mark.asyncio
    async def test_long_thread_with_limit(self):
        """Verify limit is respected for long threads."""
        client = AsyncMock()

        # Create 20 messages
        messages = [
            {"ts": f"{i}.0", "text": f"Message {i}", "user": "U1"}
            for i in range(1, 21)
        ]
        client.conversations_replies.return_value = {"messages": messages}

        result = await _fetch_thread_context_for_reply(
            client, "C123", "1.0", "20.0", limit=5
        )

        # Should only get last 5 before current (messages 15-19)
        lines = result.split("\n\n")
        assert len(lines) == 5
        assert "Message 15" in lines[0]
        assert "Message 19" in lines[-1]

    @pytest.mark.asyncio
    async def test_all_messages_filtered_out(self):
        """When all messages are filtered, return None."""
        client = AsyncMock()
        client.conversations_replies.return_value = {
            "messages": [
                {"ts": "1.0", "text": "", "user": "U1"},  # Empty
                {"ts": "2.0", "text": "Do you want to implement this plan?", "bot_id": "B1"},
                {"ts": "3.0", "text": ":mag: Bug detected", "bot_id": "B1"},
                {"ts": "4.0", "text": "Current", "user": "U1"},
            ]
        }

        result = await _fetch_thread_context_for_reply(
            client, "C123", "1.0", "4.0", limit=10
        )

        assert result is None
