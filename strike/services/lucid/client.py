"""HTTP client for the Lucid Charts REST API.

Provides read-only access to Lucid documents — search, metadata,
page listing, and PNG export for visual analysis.
"""

from __future__ import annotations

import base64
import logging
from typing import Any

import aiohttp

log = logging.getLogger("strike.lucid")

_BASE_URL = "https://api.lucid.co"


class LucidClient:
    """Async HTTP client for the Lucid REST API."""

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Lucid-Api-Version": "1",
                    "Accept": "application/json",
                }
            )
        return self._session

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict | bytes:
        session = await self._get_session()
        url = f"{_BASE_URL}{path}"
        async with session.request(method, url, **kwargs) as resp:
            if resp.status != 200:
                body = await resp.text()
                log.error("Lucid %s %s returned %d: %s", method, path, resp.status, body[:500])
                raise aiohttp.ClientResponseError(
                    resp.request_info,
                    resp.history,
                    status=resp.status,
                    message=body[:500],
                )
            content_type = resp.headers.get("Content-Type", "")
            if "image/" in content_type:
                return await resp.read()
            return await resp.json()

    # ── Public tools ─────────────────────────────────────────────────

    async def search_documents(self, keywords: str | None = None) -> str:
        """Search Lucid documents by keyword.

        POST /documents/search with product filter for Lucidchart and Lucidspark.
        """
        body: dict[str, Any] = {"product": ["lucidchart", "lucidspark"]}
        if keywords:
            body["keywords"] = keywords

        try:
            data = await self._request("POST", "/documents/search", json=body)
        except aiohttp.ClientResponseError as e:
            return f"Lucid search error ({e.status}): {e.message}"

        docs = data if isinstance(data, list) else data.get("results", data.get("documents", []))
        if not docs:
            return "No Lucid documents found."

        lines: list[str] = []
        for doc in docs:
            title = doc.get("title", "Untitled")
            doc_id = doc.get("documentId", doc.get("id", "?"))
            product = doc.get("product", "unknown")
            edit_url = doc.get("editUrl", "")
            lines.append(f"- **{title}** (id: {doc_id}, product: {product}) — {edit_url}")

        return f"Found {len(lines)} documents:\n\n" + "\n".join(lines)

    async def get_document(self, document_id: str) -> str:
        """Get metadata for a specific Lucid document."""
        try:
            data = await self._request("GET", f"/documents/{document_id}")
        except aiohttp.ClientResponseError as e:
            return f"Lucid document error ({e.status}): {e.message}"

        if not isinstance(data, dict):
            return f"Unexpected response: {str(data)[:500]}"

        title = data.get("title", "Untitled")
        product = data.get("product", "unknown")
        page_count = data.get("pageCount", "?")
        owner = data.get("owner", {})
        owner_name = owner.get("name", owner.get("email", "unknown"))
        created = data.get("createdDate", "?")
        modified = data.get("lastModifiedDate", "?")
        edit_url = data.get("editUrl", "")
        view_url = data.get("viewUrl", "")

        return (
            f"**{title}**\n"
            f"- Product: {product}\n"
            f"- Pages: {page_count}\n"
            f"- Owner: {owner_name}\n"
            f"- Created: {created}\n"
            f"- Last modified: {modified}\n"
            f"- Edit URL: {edit_url}\n"
            f"- View URL: {view_url}"
        )

    async def get_document_pages(self, document_id: str) -> str:
        """List all pages in a Lucid document."""
        try:
            data = await self._request("GET", f"/documents/{document_id}/pages")
        except aiohttp.ClientResponseError as e:
            return f"Lucid pages error ({e.status}): {e.message}"

        pages = data if isinstance(data, list) else data.get("pages", [])
        if not pages:
            return "No pages found in this document."

        lines: list[str] = []
        for page in pages:
            page_id = page.get("id", "?")
            title = page.get("title", "Untitled")
            index = page.get("index", "?")
            lines.append(f"- Page {index}: **{title}** (id: {page_id})")

        return f"Found {len(lines)} pages:\n\n" + "\n".join(lines)

    async def export_document_image(self, document_id: str, page_id: str = "0_0") -> list[dict]:
        """Export a document page as PNG and return image content blocks."""
        try:
            session = await self._get_session()
            url = f"{_BASE_URL}/documents/{document_id}/contents/pdf"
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
