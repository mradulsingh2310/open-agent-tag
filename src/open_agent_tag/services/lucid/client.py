"""Minimal Lucid REST client — PNG export only.

Search, metadata, and document listing are now handled by the Lucid MCP
server (mcp__lucid__*). This client exists solely for PNG export, which
the Lucid MCP server does not provide and is needed for visual verification
of created diagrams.
"""

from __future__ import annotations

import base64
import logging

import aiohttp

log = logging.getLogger("open_agent_tag.lucid")

_BASE_URL = "https://api.lucid.co"


class LucidExportClient:
    """Exports Lucid document pages as PNG images via the REST API."""

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Lucid-Api-Version": "1",
                }
            )
        return self._session

    async def export_document_image(self, document_id: str, page_id: str = "0_0") -> list[dict]:
        """Export a document page as PNG and return image content blocks."""
        try:
            session = await self._get_session()
            url = f"{_BASE_URL}/documents/{document_id}/contents"
            params = {"pageId": page_id}
            headers = {"Accept": "image/png"}
            async with session.get(url, params=params, headers=headers) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    log.error(
                        "Lucid export %s/%s returned %d: %s",
                        document_id,
                        page_id,
                        resp.status,
                        body[:500],
                    )
                    return [
                        {
                            "type": "text",
                            "text": f"Lucid export error ({resp.status}): {body[:500]}",
                        }
                    ]
                png_bytes = await resp.read()
        except Exception as e:
            return [{"type": "text", "text": f"Lucid export failed: {e}"}]

        b64 = base64.b64encode(png_bytes).decode("ascii")
        return [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": b64,
                },
            }
        ]

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
