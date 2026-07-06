"""HTTP client for the Grafana REST API.

Focused on Loki log queries and dashboard search — the two operations
needed by the bug-fix automation workflow.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import urlencode

import aiohttp

log = logging.getLogger("open_agent_tag.grafana")


class GrafanaClient:
    """HTTP client for Grafana API — Loki log queries and dashboard search."""

    def __init__(self, url: str, token: str) -> None:
        self._base_url = url.rstrip("/")
        self._token = token
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Accept": "application/json",
                }
            )
        return self._session

    async def query_loki(
        self,
        query: str,
        start: str | None = None,
        end: str | None = None,
        limit: int = 100,
    ) -> str:
        """Run a LogQL query against Loki via the Grafana proxy.

        Args:
            query: LogQL query string (e.g. ``{app="backend"} |= "error"``).
            start: Start time (RFC3339 or relative like ``now-1h``).
            end: End time (RFC3339 or relative).
            limit: Max number of log lines to return.
        """
        session = await self._get_session()
        params: dict[str, Any] = {"query": query, "limit": limit}
        if start:
            params["start"] = start
        if end:
            params["end"] = end

        url = f"{self._base_url}/loki/api/v1/query_range"
        async with session.get(url, params=params) as resp:
            if resp.status != 200:
                body = await resp.text()
                log.error("Grafana Loki query returned %d: %s", resp.status, body[:500])
                return f"Grafana Loki error ({resp.status}): {body[:500]}"
            data = await resp.json()

        return self._format_loki_results(data)

    def _format_loki_results(self, data: dict) -> str:
        """Format Loki query_range response into readable text."""
        status = data.get("status", "unknown")
        if status != "success":
            return f"Loki query failed with status: {status}"

        results = data.get("data", {}).get("result", [])
        if not results:
            return "No log entries found."

        lines: list[str] = []
        for stream in results:
            labels = stream.get("stream", {})
            label_str = ", ".join(f"{k}={v}" for k, v in labels.items())
            for ts, line in stream.get("values", []):
                lines.append(f"[{label_str}] {line}")

        if not lines:
            return "No log entries found."

        return f"Found {len(lines)} log entries:\n\n" + "\n".join(lines)

    async def search_dashboards(self, query: str) -> str:
        """Search Grafana dashboards by keyword.

        Args:
            query: Search term to find dashboards.
        """
        session = await self._get_session()
        url = f"{self._base_url}/api/search"
        params = {"query": query, "type": "dash-db"}

        async with session.get(url, params=params) as resp:
            if resp.status != 200:
                body = await resp.text()
                log.error("Grafana dashboard search returned %d: %s", resp.status, body[:500])
                return f"Grafana search error ({resp.status}): {body[:500]}"
            data = await resp.json()

        if not data:
            return "No dashboards found."

        lines = []
        for dash in data:
            title = dash.get("title", "Untitled")
            uid = dash.get("uid", "")
            url = dash.get("url", "")
            full_url = f"{self._base_url}{url}" if url else ""
            lines.append(f"- **{title}** (uid: {uid}) — {full_url}")

        return f"Found {len(lines)} dashboards:\n\n" + "\n".join(lines)

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
