"""Tests for Lucid Charts tool registration in mcp_server.py.

Search/metadata/create/edit tools are now provided by the Lucid MCP server.
Only the PNG export tool remains as a Open Agent Tag tool.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from open_agent_tag.tools.schemas import _TOOL_GROUPS, _TOOL_SCHEMAS, _validate_tool_args


class TestLucidToolGroup:
    """Verify lucid tool group is properly registered."""

    def test_lucid_group_exists(self):
        assert "lucid" in _TOOL_GROUPS

    def test_lucid_group_tools(self):
        expected = {
            "export_lucid_diagram",
            "lucid_mcp_call",
            "list_lucid_tools",
        }
        assert _TOOL_GROUPS["lucid"] == expected

    def test_all_lucid_tools_have_schemas(self):
        for tool_name in _TOOL_GROUPS["lucid"]:
            assert tool_name in _TOOL_SCHEMAS, f"Missing schema for {tool_name}"


class TestLucidToolValidation:
    """Test arg validation for Lucid export tool."""

    def test_export_lucid_diagram_valid_with_page(self):
        assert (
            _validate_tool_args("export_lucid_diagram", {"document_id": "doc-1", "page_id": "1_0"})
            is None
        )

    def test_export_lucid_diagram_valid_without_page(self):
        assert _validate_tool_args("export_lucid_diagram", {"document_id": "doc-1"}) is None

    def test_export_lucid_diagram_missing_document_id(self):
        result = _validate_tool_args("export_lucid_diagram", {})
        assert result is not None
        assert "Missing required" in result


class TestDispatcherLucid:
    """Test ToolDispatcher handler methods for Lucid."""

    def _make_dispatcher(self, lucid_export_client=None):
        from open_agent_tag.tools.dispatcher import ToolDispatcher

        return ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            lucid_export_client=lucid_export_client,
        )

    @pytest.mark.asyncio
    async def test_export_unavailable_returns_list(self):
        d = self._make_dispatcher()
        result = await d._handle_export_lucid_diagram({"document_id": "d1"})
        assert isinstance(result, list)
        assert "LUCID_API_KEY not configured" in result[0]["text"]

    @pytest.mark.asyncio
    async def test_export_delegates_to_client(self):
        mock_lucid = AsyncMock()
        image_blocks = [{"type": "image", "source": {"type": "base64", "data": "abc"}}]
        mock_lucid.export_document_image = AsyncMock(return_value=image_blocks)
        d = self._make_dispatcher(lucid_export_client=mock_lucid)
        result = await d._handle_export_lucid_diagram({"document_id": "doc-1", "page_id": "1_0"})
        assert result == image_blocks
        mock_lucid.export_document_image.assert_called_once_with(
            document_id="doc-1",
            page_id="1_0",
        )

    @pytest.mark.asyncio
    async def test_export_uses_default_page_id(self):
        mock_lucid = AsyncMock()
        mock_lucid.export_document_image = AsyncMock(return_value=[])
        d = self._make_dispatcher(lucid_export_client=mock_lucid)
        await d._handle_export_lucid_diagram({"document_id": "doc-1"})
        mock_lucid.export_document_image.assert_called_once_with(
            document_id="doc-1",
            page_id="0_0",
        )
