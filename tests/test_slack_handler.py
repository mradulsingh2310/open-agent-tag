"""Tests for strike.slack_handler DM support."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from strike.slack_handler import _handle_query, _should_handle_dm

BOT_ID = "U1234BOT"


# ── _should_handle_dm ────────────────────────────────────────────────


class TestShouldHandleDM:
    """Pure-function tests — no mocks needed."""

    def test_dm_with_mention_skipped(self):
        """DMs with @mention are handled by app_mention, not handle_dm."""
        event = {"channel_type": "im", "text": f"<@{BOT_ID}> hello"}
        assert _should_handle_dm(event, BOT_ID) is False

    def test_group_dm_with_mention_skipped(self):
        event = {"channel_type": "mpim", "text": f"<@{BOT_ID}> hello"}
        assert _should_handle_dm(event, BOT_ID) is False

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

    def test_missing_channel_type(self):
        event = {"text": f"<@{BOT_ID}> hello"}
        assert _should_handle_dm(event, BOT_ID) is False


# ── _handle_query ────────────────────────────────────────────────────


def _make_mocks():
    """Build mock say/client objects with sensible defaults."""
    say = AsyncMock()
    client = AsyncMock()
    client.chat_postMessage.return_value = {"ts": "placeholder_ts"}
    config = AsyncMock()
    dispatcher = AsyncMock()
    return say, client, config, dispatcher


@pytest.mark.asyncio
class TestHandleQuery:
    async def test_empty_query_sends_help(self):
        say, client, config, dispatcher = _make_mocks()

        await _handle_query(
            user_query="",
            channel="C123",
            ts="1.0",
            thread_ts="1.0",
            bot_user_id=BOT_ID,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
        )

        say.assert_awaited_once()
        assert "Ask me a question" in say.call_args.kwargs["text"]
        client.chat_postMessage.assert_not_awaited()

    @patch("strike.slack_handler.run_agent", new_callable=AsyncMock)
    async def test_normal_query(self, mock_run_agent):
        mock_run_agent.return_value = "Here is the answer"
        say, client, config, dispatcher = _make_mocks()

        await _handle_query(
            user_query="what repos?",
            channel="C123",
            ts="1.0",
            thread_ts="1.0",
            bot_user_id=BOT_ID,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
        )

        # Should post placeholder then deliver response
        client.chat_postMessage.assert_awaited_once()
        mock_run_agent.assert_awaited_once()
        assert mock_run_agent.call_args.kwargs["query"] == "what repos?"

    @patch("strike.slack_handler.run_agent", new_callable=AsyncMock)
    async def test_thread_followup_builds_context(self, mock_run_agent):
        mock_run_agent.return_value = "answer"
        say, client, config, dispatcher = _make_mocks()
        client.conversations_replies.return_value = {
            "messages": [
                {"text": "first question", "user": "U_USER"},
                {"text": "bot reply", "bot_id": "B_BOT"},
                {"text": "follow up", "user": "U_USER"},
            ]
        }

        await _handle_query(
            user_query="follow up",
            channel="C123",
            ts="3.0",
            thread_ts="1.0",  # different from ts → thread follow-up
            bot_user_id=BOT_ID,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
        )

        client.conversations_replies.assert_awaited_once()
        # run_agent should receive thread_context
        assert mock_run_agent.call_args.kwargs["thread_context"] is not None

    @patch("strike.slack_handler.run_agent", new_callable=AsyncMock)
    async def test_agent_exception_shows_error(self, mock_run_agent):
        mock_run_agent.side_effect = RuntimeError("boom")
        say, client, config, dispatcher = _make_mocks()

        await _handle_query(
            user_query="cause an error",
            channel="C123",
            ts="1.0",
            thread_ts="1.0",
            bot_user_id=BOT_ID,
            say=say,
            client=client,
            config=config,
            dispatcher=dispatcher,
        )

        # Should update placeholder with error message
        client.chat_update.assert_awaited_once()
        assert "error" in client.chat_update.call_args.kwargs["text"].lower()
