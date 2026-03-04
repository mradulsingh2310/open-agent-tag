"""Tests for Lucid Charts tool registration in mcp_server.py."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from strike.tools.schemas import _TOOL_GROUPS, _TOOL_SCHEMAS, _validate_tool_args


class TestLucidToolGroup:
    """Verify lucid tool group is properly registered."""

    def test_lucid_group_exists(self):
        assert "lucid" in _TOOL_GROUPS

    def test_lucid_group_tools(self):
        expected = {
            "search_lucid_documents",
            "get_lucid_document",
            "get_lucid_document_pages",
            "export_lucid_diagram",
        }
        assert _TOOL_GROUPS["lucid"] == expected

    def test_all_lucid_tools_have_schemas(self):
        for tool_name in _TOOL_GROUPS["lucid"]:
            assert tool_name in _TOOL_SCHEMAS, f"Missing schema for {tool_name}"


class TestLucidToolValidation:
    """Test arg validation for Lucid tools."""

    def test_search_lucid_documents_no_args(self):
        # keywords is optional
        assert _validate_tool_args("search_lucid_documents", {}) is None

    def test_search_lucid_documents_with_keywords(self):
        assert _validate_tool_args("search_lucid_documents", {"keywords": "architecture"}) is None

    def test_search_lucid_documents_wrong_type(self):
        result = _validate_tool_args("search_lucid_documents", {"keywords": 123})
        assert result is not None
        assert "must be string" in result

    def test_get_lucid_document_valid(self):
        assert _validate_tool_args("get_lucid_document", {"document_id": "doc-1"}) is None

    def test_get_lucid_document_missing_id(self):
        result = _validate_tool_args("get_lucid_document", {})
        assert result is not None
        assert "Missing required" in result

    def test_get_lucid_document_pages_valid(self):
        assert _validate_tool_args("get_lucid_document_pages", {"document_id": "doc-1"}) is None

    def test_get_lucid_document_pages_missing_id(self):
        result = _validate_tool_args("get_lucid_document_pages", {})
        assert result is not None
        assert "Missing required" in result

    def test_export_lucid_diagram_valid_with_page(self):
        assert (
            _validate_tool_args("export_lucid_diagram", {"document_id": "doc-1", "page_id": "1_0"})
            is None
        )

    def test_export_lucid_diagram_valid_without_page(self):
        # page_id is optional
        assert _validate_tool_args("export_lucid_diagram", {"document_id": "doc-1"}) is None

    def test_export_lucid_diagram_missing_document_id(self):
        result = _validate_tool_args("export_lucid_diagram", {})
        assert result is not None
        assert "Missing required" in result


class TestDispatcherLucid:
    """Test ToolDispatcher handler methods for Lucid."""

    def _make_dispatcher(self, lucid_client=None):
        from strike.tools.dispatcher import ToolDispatcher

        return ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            lucid_client=lucid_client,
        )

    @pytest.mark.asyncio
    async def test_search_unavailable_when_no_client(self):
        d = self._make_dispatcher()
        result = await d._handle_search_lucid_documents({"keywords": "arch"})
        assert "LUCID_API_KEY not configured" in result

    @pytest.mark.asyncio
    async def test_get_document_unavailable_when_no_client(self):
        d = self._make_dispatcher()
        result = await d._handle_get_lucid_document({"document_id": "d1"})
        assert "LUCID_API_KEY not configured" in result

    @pytest.mark.asyncio
    async def test_get_pages_unavailable_when_no_client(self):
        d = self._make_dispatcher()
        result = await d._handle_get_lucid_document_pages({"document_id": "d1"})
        assert "LUCID_API_KEY not configured" in result

    @pytest.mark.asyncio
    async def test_export_unavailable_returns_list(self):
        d = self._make_dispatcher()
        result = await d._handle_export_lucid_diagram({"document_id": "d1"})
        assert isinstance(result, list)
        assert "LUCID_API_KEY not configured" in result[0]["text"]

    @pytest.mark.asyncio
    async def test_search_delegates_to_client(self):
        mock_lucid = AsyncMock()
        mock_lucid.search_documents = AsyncMock(return_value="Found 2 documents")
        d = self._make_dispatcher(lucid_client=mock_lucid)
        result = await d._handle_search_lucid_documents({"keywords": "arch"})
        assert result == "Found 2 documents"
        mock_lucid.search_documents.assert_called_once_with(keywords="arch")

    @pytest.mark.asyncio
    async def test_get_document_delegates_to_client(self):
        mock_lucid = AsyncMock()
        mock_lucid.get_document = AsyncMock(return_value="**My Doc**\n- Product: lucidchart")
        d = self._make_dispatcher(lucid_client=mock_lucid)
        result = await d._handle_get_lucid_document({"document_id": "doc-1"})
        assert "My Doc" in result
        mock_lucid.get_document.assert_called_once_with(document_id="doc-1")

    @pytest.mark.asyncio
    async def test_get_pages_delegates_to_client(self):
        mock_lucid = AsyncMock()
        mock_lucid.get_document_pages = AsyncMock(return_value="Found 3 pages")
        d = self._make_dispatcher(lucid_client=mock_lucid)
        result = await d._handle_get_lucid_document_pages({"document_id": "doc-1"})
        assert result == "Found 3 pages"
        mock_lucid.get_document_pages.assert_called_once_with(document_id="doc-1")

    @pytest.mark.asyncio
    async def test_export_delegates_to_client(self):
        mock_lucid = AsyncMock()
        image_blocks = [{"type": "image", "source": {"type": "base64", "data": "abc"}}]
        mock_lucid.export_document_image = AsyncMock(return_value=image_blocks)
        d = self._make_dispatcher(lucid_client=mock_lucid)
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
        d = self._make_dispatcher(lucid_client=mock_lucid)
        await d._handle_export_lucid_diagram({"document_id": "doc-1"})
        mock_lucid.export_document_image.assert_called_once_with(
            document_id="doc-1",
            page_id="0_0",
        )
