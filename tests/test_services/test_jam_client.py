"""Tests for open_agent_tag.services.jam.client — Jam.dev MCP HTTP client."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.services.jam.client import JamClient


@pytest.fixture
def client():
    return JamClient(api_key="test-key")


class TestJamClientInit:
    def test_stores_api_key(self):
        c = JamClient(api_key="abc123")
        assert c._api_key == "abc123"

    def test_session_starts_none(self):
        c = JamClient(api_key="abc123")
        assert c._session is None

    def test_mcp_session_id_starts_none(self):
        c = JamClient(api_key="abc123")
        assert c._mcp_session_id is None


class TestInitialize:
    """Test the MCP session initialization flow."""

    @pytest.mark.asyncio
    async def test_initialize_success(self, client):
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.headers = {"Mcp-Session-Id": "test-session-123"}
        mock_resp.json = AsyncMock(return_value={"jsonrpc": "2.0", "id": 0, "result": {}})

        mock_session = AsyncMock()
        mock_session.post = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        mock_session.close = AsyncMock()

        with patch("aiohttp.ClientSession", return_value=mock_session):
            await client._initialize()

        assert client._mcp_session_id == "test-session-123"
        mock_session.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_initialize_already_initialized(self, client):
        client._mcp_session_id = "existing-session"

        with patch("aiohttp.ClientSession") as mock_client_session:
            await client._initialize()
            mock_client_session.assert_not_called()

    @pytest.mark.asyncio
    async def test_initialize_http_error(self, client):
        mock_resp = AsyncMock()
        mock_resp.status = 401
        mock_resp.text = AsyncMock(return_value="Unauthorized")

        mock_session = AsyncMock()
        mock_session.post = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        mock_session.close = AsyncMock()

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(RuntimeError, match="Failed to initialize Jam MCP session"):
                await client._initialize()

    @pytest.mark.asyncio
    async def test_initialize_missing_session_id(self, client):
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.headers = {}  # Missing Mcp-Session-Id
        mock_resp.json = AsyncMock(return_value={"jsonrpc": "2.0", "id": 0, "result": {}})

        mock_session = AsyncMock()
        mock_session.post = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        mock_session.close = AsyncMock()

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(RuntimeError, match="did not return a session ID"):
                await client._initialize()


class TestExtractText:
    def test_text_blocks(self, client):
        content = [
            {"type": "text", "text": "line 1"},
            {"type": "text", "text": "line 2"},
        ]
        assert client._extract_text(content) == "line 1\nline 2"

    def test_plain_string_passthrough(self, client):
        assert client._extract_text("raw error") == "raw error"

    def test_empty_list_returns_json(self, client):
        result = client._extract_text([])
        assert result == "[]"

    def test_non_text_blocks_returns_json(self, client):
        content = [{"type": "image", "data": "abc"}]
        result = client._extract_text(content)
        assert '"type": "image"' in result


class TestCallTool:
    """Test the JSON-RPC _call_tool method with mocked HTTP."""

    @pytest.mark.asyncio
    async def test_successful_call(self, client):
        # Mock the session ID to bypass initialization
        client._mcp_session_id = "test-session-123"

        # SSE format response (text/event-stream)
        sse_response = 'event: message\ndata: {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "Bug details here"}]}}'

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.text = AsyncMock(return_value=sse_response)

        mock_session = AsyncMock()
        mock_session.closed = False
        mock_session.post = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        client._session = mock_session

        content = await client._call_tool("getDetails", {"jamId": "abc"})
        assert content == [{"type": "text", "text": "Bug details here"}]

    @pytest.mark.asyncio
    async def test_http_error_returns_error_string(self, client):
        # Mock the session ID to bypass initialization
        client._mcp_session_id = "test-session-123"

        mock_resp = AsyncMock()
        mock_resp.status = 500
        mock_resp.text = AsyncMock(return_value="Internal Server Error")

        mock_session = AsyncMock()
        mock_session.closed = False
        mock_session.post = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        client._session = mock_session

        result = await client._call_tool("getJamDetails", {"jamId": "abc"})
        assert "Jam API error (500)" in result

    @pytest.mark.asyncio
    async def test_jsonrpc_error_returns_error_string(self, client):
        # Mock the session ID to bypass initialization
        client._mcp_session_id = "test-session-123"

        # SSE format response with error
        sse_response = 'event: message\ndata: {"jsonrpc": "2.0", "id": 1, "error": {"code": -32600, "message": "Invalid request"}}'

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.text = AsyncMock(return_value=sse_response)

        mock_session = AsyncMock()
        mock_session.closed = False
        mock_session.post = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        client._session = mock_session

        result = await client._call_tool("getDetails", {"jamId": "abc"})
        assert "Jam MCP error" in result


class TestPublicMethods:
    """Test that public methods call _call_tool with the right tool name and args."""

    @pytest.mark.asyncio
    async def test_get_details(self, client):
        client._call_tool = AsyncMock(return_value=[{"type": "text", "text": "details"}])
        result = await client.get_details("jam-123")
        client._call_tool.assert_called_once_with("getDetails", {"jamId": "jam-123"})
        assert result == "details"

    @pytest.mark.asyncio
    async def test_get_console_logs_no_level(self, client):
        client._call_tool = AsyncMock(return_value=[{"type": "text", "text": "logs"}])
        result = await client.get_console_logs("jam-123")
        client._call_tool.assert_called_once_with("getConsoleLogs", {"jamId": "jam-123"})
        assert result == "logs"

    @pytest.mark.asyncio
    async def test_get_console_logs_with_level(self, client):
        client._call_tool = AsyncMock(return_value=[{"type": "text", "text": "errors"}])
        result = await client.get_console_logs("jam-123", level="error")
        client._call_tool.assert_called_once_with(
            "getConsoleLogs", {"jamId": "jam-123", "level": "error"}
        )

    @pytest.mark.asyncio
    async def test_get_network_requests_no_status(self, client):
        client._call_tool = AsyncMock(return_value=[{"type": "text", "text": "reqs"}])
        await client.get_network_requests("jam-123")
        client._call_tool.assert_called_once_with("getNetworkRequests", {"jamId": "jam-123"})

    @pytest.mark.asyncio
    async def test_get_network_requests_with_status(self, client):
        client._call_tool = AsyncMock(return_value=[{"type": "text", "text": "reqs"}])
        await client.get_network_requests("jam-123", status="4xx")
        client._call_tool.assert_called_once_with(
            "getNetworkRequests", {"jamId": "jam-123", "status": "4xx"}
        )

    @pytest.mark.asyncio
    async def test_get_screenshot_returns_content_blocks(self, client):
        blocks = [{"type": "image", "data": "base64..."}]
        client._call_tool = AsyncMock(return_value=blocks)
        result = await client.get_screenshot("jam-123")
        client._call_tool.assert_called_once_with("getScreenshots", {"jamId": "jam-123"})
        assert result == blocks

    @pytest.mark.asyncio
    async def test_get_screenshot_string_fallback(self, client):
        client._call_tool = AsyncMock(return_value="error message")
        result = await client.get_screenshot("jam-123")
        assert result == [{"type": "text", "text": "error message"}]

    @pytest.mark.asyncio
    async def test_get_user_events(self, client):
        client._call_tool = AsyncMock(return_value=[{"type": "text", "text": "clicks"}])
        result = await client.get_user_events("jam-123")
        client._call_tool.assert_called_once_with("getUserEvents", {"jamId": "jam-123"})
        assert result == "clicks"

    @pytest.mark.asyncio
    async def test_get_metadata(self, client):
        client._call_tool = AsyncMock(return_value=[{"type": "text", "text": "meta"}])
        result = await client.get_metadata("jam-123")
        client._call_tool.assert_called_once_with("getMetadata", {"jamId": "jam-123"})

    @pytest.mark.asyncio
    async def test_get_video_transcript(self, client):
        client._call_tool = AsyncMock(return_value=[{"type": "text", "text": "transcript"}])
        result = await client.get_video_transcript("jam-123")
        client._call_tool.assert_called_once_with("getVideoTranscript", {"jamId": "jam-123"})

    @pytest.mark.asyncio
    async def test_analyze_video(self, client):
        client._call_tool = AsyncMock(return_value=[{"type": "text", "text": "analysis"}])
        result = await client.analyze_video("jam-123")
        client._call_tool.assert_called_once_with("analyzeVideo", {"jamId": "jam-123"})


class TestClose:
    @pytest.mark.asyncio
    async def test_close_with_open_session(self, client):
        mock_session = AsyncMock()
        mock_session.closed = False
        client._session = mock_session
        await client.close()
        mock_session.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_close_with_no_session(self, client):
        await client.close()  # should not raise
