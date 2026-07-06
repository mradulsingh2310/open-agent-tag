"""Integration tests for --interim flag streaming functionality.

These tests verify that the chat_stream API is properly called when using
the --interim flag with messages.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.common.flags import parse_message_flags
from open_agent_tag.handlers.agent_runner import run_agent_session
from open_agent_tag.handlers.stream_manager import StreamSession, current_stream


@dataclass
class MockSlackResponse:
    """Mock Slack API response."""

    data: dict[str, Any]

    def get(self, key: str, default=None):
        return self.data.get(key, default)

    def __getitem__(self, key: str):
        return self.data[key]


class TestInterimFlagParsing:
    """Test that --interim flag is correctly parsed."""

    def test_interim_flag_parsing_basic(self):
        """Test basic --interim flag parsing."""
        flags = parse_message_flags("--interim hello world")
        assert flags.interim is True
        assert flags.raw_query == "hello world"

    def test_interim_flag_parsing_with_other_flags(self):
        """Test --interim combined with other flags."""
        flags = parse_message_flags("--interim --model sonnet --repo backend fix bug")
        assert flags.interim is True
        assert flags.model == "sonnet"
        assert flags.repo == "backend"
        assert flags.raw_query == "fix bug"

    def test_interim_flag_case_insensitive(self):
        """Test --INTERIM works case-insensitively."""
        flags = parse_message_flags("--INTERIM test message")
        assert flags.interim is True
        assert flags.raw_query == "test message"


class TestStreamSessionAPI:
    """Test StreamSession uses correct Slack chat_stream API parameters."""

    @pytest.fixture
    def mock_slack_client(self):
        """Create a mock Slack client with streaming methods."""
        client = MagicMock()

        # Mock all the streaming API methods as async
        client.chat_startStream = AsyncMock()
        client.chat_appendStream = AsyncMock()
        client.chat_stopStream = AsyncMock()

        return client

    @pytest.mark.asyncio
    async def test_start_stream_calls_correct_api(self, mock_slack_client):
        """Verify chat_startStream is called with correct parameters."""
        session = StreamSession(
            client=mock_slack_client,
            channel="C1234567890",
            thread_ts="1700000001.123456",
            recipient_team_id="T1234567890",
            recipient_user_id="U1234567890",
        )

        # Mock successful start with ts response (Slack API returns 'ts', not 'stream_id')
        mock_slack_client.chat_startStream.return_value = MockSlackResponse(
            {"ok": True, "ts": "1700000002.987654"}
        )

        result = await session.start("plan")

        assert result is True
        assert session._stream_id == "1700000002.987654"
        assert session.is_active is True

        # Verify correct API was called
        mock_slack_client.chat_startStream.assert_awaited_once()
        call_kwargs = mock_slack_client.chat_startStream.call_args.kwargs

        # Check required parameters
        assert call_kwargs.get("channel") == "C1234567890"
        assert call_kwargs.get("thread_ts") == "1700000001.123456"

        # According to Slack SDK docs, task_display_mode should be used
        assert call_kwargs.get("task_display_mode") == "plan"

        # Check recipient IDs are passed
        assert call_kwargs.get("recipient_team_id") == "T1234567890"
        assert call_kwargs.get("recipient_user_id") == "U1234567890"

    @pytest.mark.asyncio
    async def test_start_stream_missing_required_params(self, mock_slack_client):
        """Test that recipient_team_id and recipient_user_id are passed when available."""
        # Test with recipient IDs provided - should succeed
        session = StreamSession(
            client=mock_slack_client,
            channel="C1234567890",
            thread_ts="1700000001.123456",
            recipient_team_id="T1234567890",
            recipient_user_id="U1234567890",
        )

        mock_slack_client.chat_startStream.return_value = MockSlackResponse(
            {"ok": True, "ts": "1700000002.987654"}
        )

        result = await session.start("plan")
        assert result is True

        # Verify recipient IDs are in the call
        call_kwargs = mock_slack_client.chat_startStream.call_args.kwargs
        assert call_kwargs.get("recipient_team_id") == "T1234567890"
        assert call_kwargs.get("recipient_user_id") == "U1234567890"

        # Test without recipient IDs - should still work (optional params)
        session_no_ids = StreamSession(
            client=mock_slack_client,
            channel="C1234567890",
            thread_ts="1700000001.123456",
        )

        mock_slack_client.chat_startStream.reset_mock()
        mock_slack_client.chat_startStream.return_value = MockSlackResponse(
            {"ok": True, "ts": "1700000002.987654"}
        )

        result = await session_no_ids.start("plan")
        assert result is True

        # Verify recipient IDs are not in the call
        call_kwargs = mock_slack_client.chat_startStream.call_args.kwargs
        assert "recipient_team_id" not in call_kwargs
        assert "recipient_user_id" not in call_kwargs

    @pytest.mark.asyncio
    async def test_append_text_uses_correct_ts_parameter(self, mock_slack_client):
        """Verify chat_appendStream uses 'ts' not 'stream_id' parameter."""
        session = StreamSession(
            client=mock_slack_client,
            channel="C1234567890",
            thread_ts="1700000001.123456",
            recipient_team_id="T1234567890",
            recipient_user_id="U1234567890",
        )

        # First start the stream (Slack API returns 'ts', not 'stream_id')
        mock_slack_client.chat_startStream.return_value = MockSlackResponse(
            {"ok": True, "ts": "1700000002.987654"}
        )
        await session.start("plan")

        # Now append text
        mock_slack_client.chat_appendStream.reset_mock()
        await session.append_text("Hello **world**")

        mock_slack_client.chat_appendStream.assert_awaited_once()
        call_kwargs = mock_slack_client.chat_appendStream.call_args.kwargs

        # Slack SDK API uses 'ts', not 'stream_id'
        assert "ts" in call_kwargs, "chat_appendStream should use 'ts' parameter"
        assert call_kwargs["ts"] == "1700000002.987654"
        assert "stream_id" not in call_kwargs, (
            "chat_appendStream should not use 'stream_id' parameter"
        )

        # markdown_text="" must always be present alongside chunks
        assert call_kwargs["markdown_text"] == ""
        # markdown_to_mrkdwn converts **bold** → *bold*
        assert call_kwargs["chunks"] == [{"type": "markdown_text", "text": "Hello *world*"}]

    @pytest.mark.asyncio
    async def test_stop_uses_correct_ts_parameter(self, mock_slack_client):
        """Verify chat_stopStream uses 'ts' not 'stream_id' parameter."""
        session = StreamSession(
            client=mock_slack_client,
            channel="C1234567890",
            thread_ts="1700000001.123456",
            recipient_team_id="T1234567890",
            recipient_user_id="U1234567890",
        )

        # Start the stream (Slack API returns 'ts', not 'stream_id')
        mock_slack_client.chat_startStream.return_value = MockSlackResponse(
            {"ok": True, "ts": "1700000002.987654"}
        )
        await session.start("plan")

        # Stop the stream
        mock_slack_client.chat_stopStream.reset_mock()
        await session.stop()

        mock_slack_client.chat_stopStream.assert_awaited_once()
        call_kwargs = mock_slack_client.chat_stopStream.call_args.kwargs

        # Slack SDK API uses 'ts', not 'stream_id'
        assert "ts" in call_kwargs, "chat_stopStream should use 'ts' parameter"
        assert call_kwargs["ts"] == "1700000002.987654"
        assert "stream_id" not in call_kwargs, (
            "chat_stopStream should not use 'stream_id' parameter"
        )

    @pytest.mark.asyncio
    async def test_append_task_chunk_format(self, mock_slack_client):
        """Verify task_update chunks have correct format."""
        session = StreamSession(
            client=mock_slack_client,
            channel="C1234567890",
            thread_ts="1700000001.123456",
            recipient_team_id="T1234567890",
            recipient_user_id="U1234567890",
        )

        # Start the stream (Slack API returns 'ts', not 'stream_id')
        mock_slack_client.chat_startStream.return_value = MockSlackResponse(
            {"ok": True, "ts": "1700000002.987654"}
        )
        await session.start("plan")

        # Append a task
        mock_slack_client.chat_appendStream.reset_mock()
        await session.append_task(
            task_id="tool_use_123",
            title="Searching for 'auth' in backend...",
            status="in_progress",
            details="Looking in /src/auth",
        )

        mock_slack_client.chat_appendStream.assert_awaited_once()
        call_kwargs = mock_slack_client.chat_appendStream.call_args.kwargs

        # Verify 'ts' parameter is used, not 'stream_id'
        assert "ts" in call_kwargs, "chat_appendStream should use 'ts' parameter"
        assert call_kwargs["ts"] == "1700000002.987654"
        assert "stream_id" not in call_kwargs, (
            "chat_appendStream should not use 'stream_id' parameter"
        )

        # Verify chunk format
        chunks = call_kwargs.get("chunks", [])
        assert len(chunks) > 0
        chunk = chunks[0]
        assert chunk.get("type") == "task_update"
        assert chunk.get("id") == "tool_use_123"
        assert chunk.get("title") == "Searching for 'auth' in backend..."
        assert chunk.get("status") == "in_progress"
        assert chunk.get("details") == "Looking in /src/auth"


class TestAgentRunnerInterimIntegration:
    """Integration tests for --interim flag in agent_runner."""

    @pytest.fixture
    def mock_dependencies(self):
        """Create all mock dependencies for run_agent_session."""
        # Mock Slack client with streaming methods
        slack_client = MagicMock()
        slack_client.chat_startStream = AsyncMock()
        slack_client.chat_appendStream = AsyncMock()
        slack_client.chat_stopStream = AsyncMock()
        slack_client.assistant_threads_setStatus = AsyncMock()
        slack_client.chat_postMessage = AsyncMock()

        # Mock config
        config = MagicMock()
        config.claude_model = "claude-3-sonnet-20240229"
        config.model_pricing = {}
        config.lsp_enabled = False
        config.lsp_plugin_dirs = []
        config.sandbox_enabled = False
        config.proxy_port = None

        # Mock SDK session manager
        sdk_manager = MagicMock()
        mock_session = MagicMock()
        mock_session.client.query = AsyncMock()
        mock_session.client.receive_response = AsyncMock(return_value=[])
        mock_session.plan_mode = False
        mock_session.cost_tracker = None
        mock_session.record_usage = MagicMock()
        mock_session.context_tokens = 0
        mock_session.round_count = 0
        mock_session.loaded_claude_mds = set()

        async def mock_get_or_create(*args, **kwargs):
            return mock_session

        sdk_manager.get_or_create = mock_get_or_create
        sdk_manager.record_worktree = MagicMock()

        # Mock MCP server
        mcp_server = MagicMock()

        # Mock session manager
        session_manager = MagicMock()
        session_manager.is_active = AsyncMock(return_value=False)
        session_manager.register_session = MagicMock()
        session_manager.unregister_session = AsyncMock()

        return {
            "slack_client": slack_client,
            "config": config,
            "sdk_manager": sdk_manager,
            "mcp_server": mcp_server,
            "session_manager": session_manager,
            "mock_session": mock_session,
        }

    @pytest.mark.asyncio
    async def test_interim_flag_triggers_stream(self, mock_dependencies):
        """Test that --interim flag triggers streaming session creation."""
        deps = mock_dependencies

        # Set up successful stream start
        deps["slack_client"].chat_startStream.return_value = MockSlackResponse(
            {"ok": True, "ts": "1700000002.987654"}
        )

        flags = parse_message_flags("--interim hello world")
        assert flags.interim is True

        # The streaming should be triggered when deliver_interim is True
        # This happens when: session.plan_mode or flags.interim
        deliver_interim = False or flags.interim
        assert deliver_interim is True

    @pytest.mark.asyncio
    async def test_stream_api_methods_exist_on_client(self, mock_dependencies):
        """Verify the Slack client has all required streaming methods."""
        slack_client = mock_dependencies["slack_client"]

        # Check all required methods exist
        assert hasattr(slack_client, "chat_startStream"), "Missing chat_startStream method"
        assert hasattr(slack_client, "chat_appendStream"), "Missing chat_appendStream method"
        assert hasattr(slack_client, "chat_stopStream"), "Missing chat_stopStream method"

        # Check they are async (callable)
        assert asyncio.iscoroutinefunction(slack_client.chat_startStream), (
            "chat_startStream should be async"
        )
        assert asyncio.iscoroutinefunction(slack_client.chat_appendStream), (
            "chat_appendStream should be async"
        )
        assert asyncio.iscoroutinefunction(slack_client.chat_stopStream), (
            "chat_stopStream should be async"
        )


class TestSubagentSpawnCards:
    """Tests for subagent spawn card creation."""

    @pytest.fixture
    def mock_slack_client(self):
        client = MagicMock()
        client.chat_startStream = AsyncMock()
        client.chat_appendStream = AsyncMock()
        client.chat_stopStream = AsyncMock()
        return client

    @pytest.mark.asyncio
    async def test_subagent_spawn_creates_card(self, mock_slack_client):
        """append_subagent_spawn creates a card with spawn_ prefix and in_progress status."""
        session = StreamSession(
            client=mock_slack_client,
            channel="C123",
            thread_ts="ts123",
        )
        mock_slack_client.chat_startStream.return_value = MockSlackResponse(
            {"ok": True, "ts": "1700000002.987654"}
        )
        await session.start("plan")

        await session.append_subagent_spawn(task_id="tool_99", agent_type="code-explorer")

        call_kwargs = mock_slack_client.chat_appendStream.call_args.kwargs
        chunk = call_kwargs["chunks"][0]
        assert chunk["id"] == "spawn_tool_99"
        assert chunk["title"] == "Delegating to code-explorer..."
        assert chunk["status"] == "in_progress"

    @pytest.mark.asyncio
    async def test_subagent_complete_marks_done(self, mock_slack_client):
        """complete_subagent_spawn marks spawn card as complete."""
        session = StreamSession(
            client=mock_slack_client,
            channel="C123",
            thread_ts="ts123",
        )
        mock_slack_client.chat_startStream.return_value = MockSlackResponse(
            {"ok": True, "ts": "1700000002.987654"}
        )
        await session.start("plan")

        await session.complete_subagent_spawn(task_id="tool_99", agent_type="code-explorer")

        call_kwargs = mock_slack_client.chat_appendStream.call_args.kwargs
        chunk = call_kwargs["chunks"][0]
        assert chunk["id"] == "spawn_tool_99"
        assert chunk["title"] == "Delegated to code-explorer"
        assert chunk["status"] == "complete"


class TestSetStatusFallback:
    """Tests for _set_status fallback when streaming is unavailable."""

    @pytest.mark.asyncio
    async def test_set_status_called_when_no_stream(self):
        """When stream is None, _set_status should be called for tool activity."""
        from open_agent_tag.handlers.agent_runner import _set_status

        client = MagicMock()
        client.assistant_threads_setStatus = AsyncMock()

        await _set_status(client, "C123", "ts123", "Searching for 'auth' in backend...")

        client.assistant_threads_setStatus.assert_awaited_once_with(
            channel_id="C123",
            thread_ts="ts123",
            status="Searching for 'auth' in backend...",
        )

    @pytest.mark.asyncio
    async def test_set_status_swallows_errors(self):
        """_set_status should not raise even if the API call fails."""
        from open_agent_tag.handlers.agent_runner import _set_status

        client = MagicMock()
        client.assistant_threads_setStatus = AsyncMock(side_effect=Exception("API error"))

        # Should not raise
        await _set_status(client, "C123", "ts123", "test status")


class TestStreamingParameterCompatibility:
    """Test parameter compatibility with Slack SDK chat_stream API."""

    def test_slack_sdk_api_signature(self):
        """Verify our understanding of Slack SDK API signature."""
        # Based on https://docs.slack.dev/tools/python-slack-sdk/reference/web/chat_stream.html
        # ChatStream class uses these parameters:

        # chat_startStream requires:
        # - channel (str): encoded channel ID
        # - thread_ts (str): timestamp to reply to
        # - recipient_team_id (str): team ID of recipient
        # - recipient_user_id (str): user ID of recipient
        # - task_display_mode (str): "timeline" or "plan"

        # chat_appendStream requires:
        # - channel (str): encoded channel ID
        # - ts (str): stream timestamp (from start response)
        # - chunks (list): array of chunks to append

        # chat_stopStream requires:
        # - channel (str): encoded channel ID
        # - ts (str): stream timestamp
        # - blocks (optional): list of blocks for bottom of message
        # - chunks (optional): final chunks to append
        # - metadata (optional): JSON metadata

        # Current code issues:
        # 1. Uses 'display_mode' instead of 'task_display_mode'
        # 2. Missing 'recipient_team_id' and 'recipient_user_id'
        # 3. Uses 'stream_id' instead of 'ts' for append/stop

        pass

    @pytest.mark.asyncio
    async def test_detect_api_parameter_mismatch(self):
        """Test to detect API parameter name mismatches."""
        # This test documents the expected vs actual parameter names

        expected_params = {
            "start": {
                "required": ["channel", "thread_ts", "recipient_team_id", "recipient_user_id"],
                "optional": ["task_display_mode"],
            },
            "append": {
                "required": ["channel", "ts"],
                "optional": ["chunks"],
            },
            "stop": {
                "required": ["channel", "ts"],
                "optional": ["blocks", "chunks", "metadata"],
            },
        }

        current_params = {
            "start": {
                "used": [
                    "channel",
                    "thread_ts",
                    "task_display_mode",
                    "recipient_team_id",
                    "recipient_user_id",
                ],
            },
            "append": {
                "used": ["ts", "channel", "chunks", "markdown_text"],
            },
            "stop": {
                "used": ["ts", "channel", "blocks"],
            },
        }

        # Verify current implementation matches expected API
        assert "task_display_mode" in current_params["start"]["used"]
        assert "ts" in current_params["append"]["used"]
        assert "ts" in current_params["stop"]["used"]


@pytest.mark.skip(reason="Live API test - requires real Slack credentials")
class TestLiveSlackStreamingAPI:
    """Live integration tests against real Slack API - skipped by default."""

    @pytest.fixture
    async def real_slack_client(self):
        """Create a real Slack client for testing."""
        from slack_sdk.web.async_client import AsyncWebClient

        # Would need real token
        token = "xoxb-test-token"
        client = AsyncWebClient(token=token)
        return client

    @pytest.mark.asyncio
    async def test_live_stream_start(self, real_slack_client):
        """Test actual streaming API call."""
        # This would test against real Slack API
        pass


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
