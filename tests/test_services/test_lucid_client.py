"""Tests for strike.services.lucid.client — Lucid Charts REST API client."""

from __future__ import annotations

import base64
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from strike.services.lucid.client import LucidClient


@pytest.fixture
def client():
    return LucidClient(api_key="test-lucid-key")


# ── Helpers ──────────────────────────────────────────────────────────


def _mock_json_response(data, status=200):
    """Create a mock aiohttp response returning JSON."""
    mock_resp = AsyncMock()
    mock_resp.status = status
    mock_resp.headers = {"Content-Type": "application/json"}
    mock_resp.json = AsyncMock(return_value=data)
    mock_resp.text = AsyncMock(return_value=str(data))
    mock_resp.request_info = MagicMock()
    mock_resp.history = ()
    return mock_resp


def _mock_binary_response(data: bytes, content_type="image/png", status=200):
    """Create a mock aiohttp response returning binary data."""
    mock_resp = AsyncMock()
    mock_resp.status = status
    mock_resp.headers = {"Content-Type": content_type}
    mock_resp.read = AsyncMock(return_value=data)
    mock_resp.text = AsyncMock(return_value="binary data")
    mock_resp.request_info = MagicMock()
    mock_resp.history = ()
    return mock_resp


def _mock_error_response(status=404, body="Not Found"):
    mock_resp = AsyncMock()
    mock_resp.status = status
    mock_resp.headers = {"Content-Type": "application/json"}
    mock_resp.text = AsyncMock(return_value=body)
    mock_resp.request_info = MagicMock()
    mock_resp.history = ()
    return mock_resp


def _set_mock_session(client, mock_resp, method="request"):
    """Attach a mock session to the client."""
    mock_session = AsyncMock()
    mock_session.closed = False
    mock_session.request = MagicMock(
        return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_resp),
            __aexit__=AsyncMock(return_value=False),
        )
    )
    mock_session.get = MagicMock(
        return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_resp),
            __aexit__=AsyncMock(return_value=False),
        )
    )
    client._session = mock_session
    return mock_session


# ── Init tests ───────────────────────────────────────────────────────


class TestLucidClientInit:
    def test_stores_api_key(self):
        c = LucidClient(api_key="my-key")
        assert c._api_key == "my-key"

    def test_session_starts_none(self):
        c = LucidClient(api_key="k")
        assert c._session is None


# ── search_documents ─────────────────────────────────────────────────


class TestSearchDocuments:
    @pytest.mark.asyncio
    async def test_returns_formatted_results(self, client):
        resp = _mock_json_response(
            {
                "results": [
                    {
                        "title": "System Architecture",
                        "documentId": "doc-1",
                        "product": "lucidchart",
                        "editUrl": "https://lucid.app/doc-1",
                    },
                    {
                        "title": "User Flow",
                        "documentId": "doc-2",
                        "product": "lucidspark",
                        "editUrl": "https://lucid.app/doc-2",
                    },
                ]
            }
        )
        _set_mock_session(client, resp)

        result = await client.search_documents(keywords="architecture")
        assert "Found 2 documents" in result
        assert "System Architecture" in result
        assert "doc-1" in result
        assert "User Flow" in result

    @pytest.mark.asyncio
    async def test_empty_results(self, client):
        resp = _mock_json_response({"results": []})
        _set_mock_session(client, resp)

        result = await client.search_documents(keywords="nonexistent")
        assert result == "No Lucid documents found."

    @pytest.mark.asyncio
    async def test_http_error(self, client):
        resp = _mock_error_response(status=403, body="Forbidden")
        _set_mock_session(client, resp)

        result = await client.search_documents(keywords="test")
        assert "Lucid search error (403)" in result

    @pytest.mark.asyncio
    async def test_no_keywords(self, client):
        resp = _mock_json_response(
            {
                "results": [
                    {"title": "Doc", "documentId": "d1", "product": "lucidchart", "editUrl": ""},
                ]
            }
        )
        _set_mock_session(client, resp)

        result = await client.search_documents()
        assert "Found 1 documents" in result


# ── get_document ─────────────────────────────────────────────────────


class TestGetDocument:
    @pytest.mark.asyncio
    async def test_returns_formatted_metadata(self, client):
        resp = _mock_json_response(
            {
                "title": "Auth Service Architecture",
                "product": "lucidchart",
                "pageCount": 3,
                "owner": {"name": "Alice", "email": "alice@example.com"},
                "createdDate": "2025-01-15",
                "lastModifiedDate": "2025-02-20",
                "editUrl": "https://lucid.app/edit/doc-1",
                "viewUrl": "https://lucid.app/view/doc-1",
            }
        )
        _set_mock_session(client, resp)

        result = await client.get_document("doc-1")
        assert "Auth Service Architecture" in result
        assert "Pages: 3" in result
        assert "Owner: Alice" in result
        assert "Created: 2025-01-15" in result

    @pytest.mark.asyncio
    async def test_http_error(self, client):
        resp = _mock_error_response(status=404, body="Not Found")
        _set_mock_session(client, resp)

        result = await client.get_document("bad-id")
        assert "Lucid document error (404)" in result


# ── get_document_pages ───────────────────────────────────────────────


class TestGetDocumentPages:
    @pytest.mark.asyncio
    async def test_returns_page_list(self, client):
        resp = _mock_json_response(
            {
                "pages": [
                    {"id": "0_0", "title": "Overview", "index": 0},
                    {"id": "1_0", "title": "Detail View", "index": 1},
                ]
            }
        )
        _set_mock_session(client, resp)

        result = await client.get_document_pages("doc-1")
        assert "Found 2 pages" in result
        assert "Overview" in result
        assert "Detail View" in result
        assert "0_0" in result

    @pytest.mark.asyncio
    async def test_empty_pages(self, client):
        resp = _mock_json_response({"pages": []})
        _set_mock_session(client, resp)

        result = await client.get_document_pages("doc-1")
        assert result == "No pages found in this document."

    @pytest.mark.asyncio
    async def test_http_error(self, client):
        resp = _mock_error_response(status=500, body="Internal Error")
        _set_mock_session(client, resp)

        result = await client.get_document_pages("doc-1")
        assert "Lucid pages error (500)" in result


# ── export_document_image ────────────────────────────────────────────


class TestExportDocumentImage:
    @pytest.mark.asyncio
    async def test_returns_base64_image_block(self, client):
        png_data = b"\x89PNG\r\n\x1a\nfake_png_data"
        resp = _mock_binary_response(png_data)
        _set_mock_session(client, resp)

        result = await client.export_document_image("doc-1", page_id="0_0")
        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["type"] == "image"
        assert result[0]["source"]["type"] == "base64"
        assert result[0]["source"]["media_type"] == "image/png"
        # Verify the data is valid base64 of our input
        decoded = base64.b64decode(result[0]["source"]["data"])
        assert decoded == png_data

    @pytest.mark.asyncio
    async def test_http_error_returns_text_block(self, client):
        resp = _mock_error_response(status=404, body="Document not found")
        _set_mock_session(client, resp)

        result = await client.export_document_image("bad-id")
        assert isinstance(result, list)
        assert result[0]["type"] == "text"
        assert "Lucid export error (404)" in result[0]["text"]

    @pytest.mark.asyncio
    async def test_default_page_id(self, client):
        png_data = b"png"
        resp = _mock_binary_response(png_data)
        mock_session = _set_mock_session(client, resp)

        await client.export_document_image("doc-1")
        # Verify default page_id was used
        call_kwargs = mock_session.get.call_args
        assert call_kwargs[1]["params"]["pageId"] == "0_0"


# ── close ────────────────────────────────────────────────────────────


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
