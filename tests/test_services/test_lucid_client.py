"""Tests for open_agent_tag.services.lucid.client — Lucid Charts PNG export client."""

from __future__ import annotations

import base64
from unittest.mock import AsyncMock, MagicMock

import pytest

from open_agent_tag.services.lucid.client import LucidExportClient


@pytest.fixture
def client():
    return LucidExportClient(api_key="test-lucid-key")


# ── Helpers ──────────────────────────────────────────────────────────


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


def _set_mock_session(client, mock_resp):
    """Attach a mock session to the client."""
    mock_session = AsyncMock()
    mock_session.closed = False
    mock_session.get = MagicMock(
        return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_resp),
            __aexit__=AsyncMock(return_value=False),
        )
    )
    client._session = mock_session
    return mock_session


# ── Init tests ───────────────────────────────────────────────────────


class TestLucidExportClientInit:
    def test_stores_api_key(self):
        c = LucidExportClient(api_key="my-key")
        assert c._api_key == "my-key"

    def test_session_starts_none(self):
        c = LucidExportClient(api_key="k")
        assert c._session is None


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
