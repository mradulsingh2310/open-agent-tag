"""Tests for open_agent_tag.services.grafana.client — Grafana REST API client."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from open_agent_tag.services.grafana.client import GrafanaClient


@pytest.fixture
def client():
    return GrafanaClient(url="https://grafana.example.com", token="test-token")


class TestGrafanaClientInit:
    def test_strips_trailing_slash(self):
        c = GrafanaClient(url="https://grafana.example.com/", token="t")
        assert c._base_url == "https://grafana.example.com"

    def test_stores_token(self):
        c = GrafanaClient(url="https://g.example.com", token="secret")
        assert c._token == "secret"

    def test_session_starts_none(self):
        c = GrafanaClient(url="https://g.example.com", token="t")
        assert c._session is None


class TestFormatLokiResults:
    def test_success_with_results(self, client):
        data = {
            "status": "success",
            "data": {
                "result": [
                    {
                        "stream": {"app": "backend", "level": "error"},
                        "values": [
                            ["1706000000000000000", "NullPointerException at line 42"],
                            ["1706000001000000000", "Connection refused"],
                        ],
                    }
                ],
            },
        }
        result = client._format_loki_results(data)
        assert "Found 2 log entries" in result
        assert "NullPointerException" in result
        assert "Connection refused" in result
        assert "app=backend" in result

    def test_success_empty_results(self, client):
        data = {"status": "success", "data": {"result": []}}
        assert client._format_loki_results(data) == "No log entries found."

    def test_failed_status(self, client):
        data = {"status": "error"}
        result = client._format_loki_results(data)
        assert "failed with status: error" in result

    def test_multiple_streams(self, client):
        data = {
            "status": "success",
            "data": {
                "result": [
                    {
                        "stream": {"app": "backend"},
                        "values": [["1", "err1"]],
                    },
                    {
                        "stream": {"app": "worker"},
                        "values": [["2", "err2"]],
                    },
                ],
            },
        }
        result = client._format_loki_results(data)
        assert "Found 2 log entries" in result
        assert "app=backend" in result
        assert "app=worker" in result


class TestQueryLoki:
    @pytest.mark.asyncio
    async def test_successful_query(self, client):
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(
            return_value={
                "status": "success",
                "data": {
                    "result": [
                        {
                            "stream": {"app": "backend"},
                            "values": [["1", "error line"]],
                        }
                    ],
                },
            }
        )

        mock_session = AsyncMock()
        mock_session.closed = False
        mock_session.get = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        client._session = mock_session

        result = await client.query_loki('{app="backend"} |= "error"')
        assert "error line" in result

    @pytest.mark.asyncio
    async def test_http_error(self, client):
        mock_resp = AsyncMock()
        mock_resp.status = 400
        mock_resp.text = AsyncMock(return_value="Bad query syntax")

        mock_session = AsyncMock()
        mock_session.closed = False
        mock_session.get = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        client._session = mock_session

        result = await client.query_loki("bad query")
        assert "Grafana Loki error (400)" in result

    @pytest.mark.asyncio
    async def test_passes_optional_params(self, client):
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(
            return_value={
                "status": "success",
                "data": {"result": []},
            }
        )

        mock_session = AsyncMock()
        mock_session.closed = False
        mock_session.get = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        client._session = mock_session

        await client.query_loki('{app="backend"}', start="now-1h", end="now", limit=50)

        call_kwargs = mock_session.get.call_args
        params = (
            call_kwargs[1]["params"] if "params" in call_kwargs[1] else call_kwargs.kwargs["params"]
        )
        assert params["start"] == "now-1h"
        assert params["end"] == "now"
        assert params["limit"] == 50


class TestSearchDashboards:
    @pytest.mark.asyncio
    async def test_successful_search(self, client):
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(
            return_value=[
                {"title": "Backend Errors", "uid": "abc123", "url": "/d/abc123/backend-errors"},
                {"title": "API Latency", "uid": "def456", "url": "/d/def456/api-latency"},
            ]
        )

        mock_session = AsyncMock()
        mock_session.closed = False
        mock_session.get = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        client._session = mock_session

        result = await client.search_dashboards("backend")
        assert "Found 2 dashboards" in result
        assert "Backend Errors" in result
        assert "abc123" in result

    @pytest.mark.asyncio
    async def test_no_results(self, client):
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value=[])

        mock_session = AsyncMock()
        mock_session.closed = False
        mock_session.get = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        client._session = mock_session

        result = await client.search_dashboards("nonexistent")
        assert result == "No dashboards found."

    @pytest.mark.asyncio
    async def test_http_error(self, client):
        mock_resp = AsyncMock()
        mock_resp.status = 403
        mock_resp.text = AsyncMock(return_value="Forbidden")

        mock_session = AsyncMock()
        mock_session.closed = False
        mock_session.get = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_resp),
                __aexit__=AsyncMock(return_value=False),
            )
        )
        client._session = mock_session

        result = await client.search_dashboards("backend")
        assert "Grafana search error (403)" in result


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
