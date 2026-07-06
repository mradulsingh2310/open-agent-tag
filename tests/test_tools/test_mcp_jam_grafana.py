"""Tests for Jam + Grafana tool registration in mcp_server.py."""

from __future__ import annotations

import pytest

from open_agent_tag.tools.schemas import _TOOL_GROUPS, _TOOL_SCHEMAS, _validate_tool_args


class TestJamToolGroup:
    """Verify jam tool group is properly registered."""

    def test_jam_group_exists(self):
        assert "jam" in _TOOL_GROUPS

    def test_jam_group_tools(self):
        expected = {
            "get_jam_details",
            "get_jam_console_logs",
            "get_jam_network_requests",
            "get_jam_screenshot",
            "get_jam_user_events",
            "get_jam_video_transcript",
            "analyze_jam_video",
        }
        assert _TOOL_GROUPS["jam"] == expected

    def test_all_jam_tools_have_schemas(self):
        for tool_name in _TOOL_GROUPS["jam"]:
            assert tool_name in _TOOL_SCHEMAS, f"Missing schema for {tool_name}"


class TestGrafanaToolGroup:
    """Verify grafana tool group is properly registered."""

    def test_grafana_group_exists(self):
        assert "grafana" in _TOOL_GROUPS

    def test_grafana_group_tools(self):
        expected = {"query_grafana_logs", "search_grafana_dashboards"}
        assert _TOOL_GROUPS["grafana"] == expected

    def test_all_grafana_tools_have_schemas(self):
        for tool_name in _TOOL_GROUPS["grafana"]:
            assert tool_name in _TOOL_SCHEMAS, f"Missing schema for {tool_name}"


class TestJamToolValidation:
    """Test arg validation for Jam tools."""

    def test_get_jam_details_valid(self):
        assert _validate_tool_args("get_jam_details", {"jam_id": "abc-123"}) is None

    def test_get_jam_details_missing_id(self):
        result = _validate_tool_args("get_jam_details", {})
        assert result is not None
        assert "Missing required" in result

    def test_get_jam_console_logs_valid_with_only_id(self):
        assert _validate_tool_args("get_jam_console_logs", {"jam_id": "abc"}) is None

    def test_get_jam_screenshot_valid(self):
        assert _validate_tool_args("get_jam_screenshot", {"jam_id": "abc"}) is None

    def test_analyze_jam_video_valid(self):
        assert _validate_tool_args("analyze_jam_video", {"jam_id": "abc"}) is None

    def test_get_jam_details_wrong_type(self):
        result = _validate_tool_args("get_jam_details", {"jam_id": 123})
        assert result is not None
        assert "must be string" in result


class TestGrafanaToolValidation:
    """Test arg validation for Grafana tools."""

    def test_query_grafana_logs_valid(self):
        assert _validate_tool_args("query_grafana_logs", {"query": '{app="backend"}'}) is None

    def test_query_grafana_logs_missing_query(self):
        result = _validate_tool_args("query_grafana_logs", {})
        assert result is not None
        assert "Missing required" in result

    def test_search_grafana_dashboards_valid(self):
        assert _validate_tool_args("search_grafana_dashboards", {"query": "backend"}) is None

    def test_search_grafana_dashboards_missing_query(self):
        result = _validate_tool_args("search_grafana_dashboards", {})
        assert result is not None
        assert "Missing required" in result


class TestDispatcherJamGrafana:
    """Test ToolDispatcher handler methods for Jam and Grafana."""

    def _make_dispatcher(self, jam_client=None, grafana_client=None):
        from unittest.mock import MagicMock

        from open_agent_tag.tools.dispatcher import ToolDispatcher

        return ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            jam_client=jam_client,
            grafana_client=grafana_client,
        )

    @pytest.mark.asyncio
    async def test_jam_unavailable_when_no_client(self):
        d = self._make_dispatcher()
        result = await d._handle_get_jam_details({"jam_id": "abc"})
        assert "JAM_API_KEY not configured" in result

    @pytest.mark.asyncio
    async def test_grafana_unavailable_when_no_client(self):
        d = self._make_dispatcher()
        result = await d._handle_query_grafana_logs({"query": "test"})
        assert "GRAFANA_URL/GRAFANA_TOKEN not configured" in result

    @pytest.mark.asyncio
    async def test_jam_screenshot_unavailable_returns_list(self):
        d = self._make_dispatcher()
        result = await d._handle_get_jam_screenshot({"jam_id": "abc"})
        assert isinstance(result, list)
        assert "JAM_API_KEY not configured" in result[0]["text"]

    @pytest.mark.asyncio
    async def test_jam_delegates_to_client(self):
        from unittest.mock import AsyncMock

        mock_jam = AsyncMock()
        mock_jam.get_details = AsyncMock(return_value="Bug details")
        d = self._make_dispatcher(jam_client=mock_jam)
        result = await d._handle_get_jam_details({"jam_id": "abc"})
        assert result == "Bug details"
        mock_jam.get_details.assert_called_once_with(jam_id="abc")

    @pytest.mark.asyncio
    async def test_grafana_delegates_to_client(self):
        from unittest.mock import AsyncMock

        mock_grafana = AsyncMock()
        mock_grafana.query_loki = AsyncMock(return_value="Found 3 log entries")
        d = self._make_dispatcher(grafana_client=mock_grafana)
        result = await d._handle_query_grafana_logs({"query": '{app="backend"}'})
        assert result == "Found 3 log entries"
