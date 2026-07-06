"""Tests for open_agent_tag.slack_handler DM support."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.agents.sdk_hooks import format_tool_status as _format_tool_status
from open_agent_tag.handlers.slack_context import SlackAppContext
from open_agent_tag.handlers.slack_events import _handle_query
from open_agent_tag.handlers.slack_helpers import _should_handle_dm

BOT_ID = "U1234BOT"


class TestShouldHandleDM:
    """Pure-function tests — no mocks needed."""

    def test_dm_with_mention_handled(self):
        """DMs with @mention are handled (no separate app_mention in DMs)."""
        event = {"channel_type": "im", "text": f"<@{BOT_ID}> hello"}
        assert _should_handle_dm(event, BOT_ID) is True

    def test_group_dm_with_mention_handled(self):
        event = {"channel_type": "mpim", "text": f"<@{BOT_ID}> hello"}
        assert _should_handle_dm(event, BOT_ID) is True

    def test_dm_without_mention(self):
        """Plain DMs (no @mention) should be handled."""
        event = {"channel_type": "im", "text": "hello"}
        assert _should_handle_dm(event, BOT_ID) is True

    def test_channel_message_ignored(self):
        event = {"channel_type": "channel", "text": f"<@{BOT_ID}> hello"}
        assert _should_handle_dm(event, BOT_ID) is False

    def test_bot_message_ignored(self):
        event = {"channel_type": "im", "text": f"<@{BOT_ID}> hi", "bot_id": "B999"}
        assert _should_handle_dm(event, BOT_ID) is False

    def test_subtype_message_ignored(self):
        event = {
            "channel_type": "im",
            "text": f"<@{BOT_ID}> hi",
            "subtype": "message_changed",
        }
        assert _should_handle_dm(event, BOT_ID) is False

    def test_file_share_subtype_allowed(self):
        """file_share subtype (image/file uploads) should be handled in DMs."""
        event = {
            "channel_type": "im",
            "text": "",
            "subtype": "file_share",
            "files": [{"id": "F123", "name": "image.png"}],
        }
        assert _should_handle_dm(event, BOT_ID) is True

    def test_missing_channel_type(self):
        event = {"text": f"<@{BOT_ID}> hello"}
        assert _should_handle_dm(event, BOT_ID) is False


class TestFormatToolStatus:
    def test_search_code_with_repo(self):
        assert _format_tool_status("search_code", {"pattern": "auth", "repo": "backend"}) == (
            "Searching for 'auth' in backend..."
        )

    def test_search_code_without_repo(self):
        assert _format_tool_status("search_code", {"pattern": "auth"}) == (
            "Searching for 'auth' across repos..."
        )

    def test_read_file(self):
        assert _format_tool_status("read_file", {"repo": "api", "path": "src/main.py"}) == (
            "Reading api/src/main.py..."
        )

    def test_search_confluence(self):
        assert _format_tool_status("search_confluence", {"query": "onboarding"}) == (
            "Searching docs for 'onboarding'..."
        )

    def test_get_pr_diff(self):
        assert _format_tool_status("get_pr_diff", {"repo": "api", "pr_number": 42}) == (
            "Reviewing changes in PR #42..."
        )

    def test_unknown_tool(self):
        assert _format_tool_status("some_new_tool", {}) == "Using some_new_tool..."

    def test_call_tool_unwrap(self):
        """call_tool should be unwrapped to show the inner tool name."""
        assert (
            _format_tool_status(
                "mcp__open_agent_tag__call_tool",
                {"tool_name": "search_code", "arguments": {"pattern": "auth", "repo": "backend"}},
            )
            == "Searching for 'auth' in backend..."
        )


def _make_ctx(sdk_manager=None, mcp_server=None):
    """Build a SlackAppContext with mock dependencies."""
    config = MagicMock()
    config.sandbox_enabled = False
    config.sandbox_excluded_commands = []
    config.claude_model = "claude-sonnet-4-5-20250929"
    dispatcher = MagicMock()

    return SlackAppContext(
        bot_user_id=BOT_ID,
        config=config,
        dispatcher=dispatcher,
        sdk_manager=sdk_manager or MagicMock(),
        mcp_server=mcp_server or MagicMock(),
    )


def _make_mocks():
    """Build mock say/client objects with sensible defaults."""
    say = AsyncMock()
    client = AsyncMock()
    client.chat_postMessage.return_value = {"ts": "msg_ts"}
    return say, client


@pytest.mark.asyncio
class TestHandleQuery:
    async def test_empty_query_sends_help(self):
        say, client = _make_mocks()
        ctx = _make_ctx()

        await _handle_query(
            user_query="",
            channel="C123",
            ts="1.0",
            thread_ts="1.0",
            say=say,
            client=client,
            ctx=ctx,
        )

        say.assert_awaited_once()
        assert "Ask me a question" in say.call_args.kwargs["text"]
        client.chat_postMessage.assert_not_awaited()

    @patch("open_agent_tag.handlers.slack_events._run_session_loop", new_callable=AsyncMock)
    async def test_normal_query(self, mock_run_loop):
        say, client = _make_mocks()
        mock_sdk = MagicMock()
        mock_sdk.get_session.return_value = None
        ctx = _make_ctx(sdk_manager=mock_sdk)

        await _handle_query(
            user_query="what repos?",
            channel="C123",
            ts="1.0",
            thread_ts="1.0",
            say=say,
            client=client,
            ctx=ctx,
        )

        import asyncio

        await asyncio.sleep(0)
        mock_run_loop.assert_called_once()

    @patch("open_agent_tag.handlers.slack_events._run_session_loop", new_callable=AsyncMock)
    async def test_thread_followup_builds_context(self, mock_run_loop):
        say, client = _make_mocks()
        client.conversations_replies.return_value = {
            "messages": [
                {"text": "first question", "user": "U_USER"},
                {"text": "bot reply", "bot_id": "B_BOT"},
                {"text": "follow up", "user": "U_USER"},
            ]
        }

        mock_sdk = MagicMock()
        mock_sdk.get_session.return_value = None
        ctx = _make_ctx(sdk_manager=mock_sdk)

        await _handle_query(
            user_query="follow up",
            channel="C123",
            ts="3.0",
            thread_ts="1.0",
            say=say,
            client=client,
            ctx=ctx,
        )

        import asyncio

        await asyncio.sleep(0)
        mock_run_loop.assert_called_once()
        call_kwargs = mock_run_loop.call_args.kwargs
        assert call_kwargs["thread_ts"] == "1.0"

    @patch("open_agent_tag.handlers.slack_events.run_agent_session", new_callable=AsyncMock)
    async def test_agent_exception_shows_error(self, mock_run_agent):
        mock_run_agent.side_effect = RuntimeError("boom")
        say, client = _make_mocks()
        mock_sdk = MagicMock()
        mock_sdk.get_session.return_value = None
        ctx = _make_ctx(sdk_manager=mock_sdk)

        await _handle_query(
            user_query="cause an error",
            channel="C123",
            ts="1.0",
            thread_ts="1.0",
            say=say,
            client=client,
            ctx=ctx,
        )
