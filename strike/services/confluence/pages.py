"""Confluence pages mixin — page operations."""

from __future__ import annotations

import logging
from typing import Any

from bs4 import BeautifulSoup

from strike.common.retry import retry

log = logging.getLogger("strike.confluence.pages")

MAX_PAGE_CHARS = 6000
MAX_IMAGES_PER_PAGE = 10


class ConfluencePagesMixin:
    """Mixin providing page operations."""

    @retry()
    async def search(
        self, query: str, space: str | None = None, limit: int = 10
    ) -> str:
        """Search Confluence using CQL. Returns titles + excerpts + URLs."""
        from .client import _diagnose_status

        cql_parts = [f'type=page AND text ~ "{query}"']
        if space:
            cql_parts.append(f'space="{space}"')
        cql = " AND ".join(cql_parts)

        session = await self._get_session()
        url = f"{self._base_url}/rest/api/content/search"
        params = {
            "cql": cql,
            "limit": str(limit),
            "expand": "content.space",
        }

        async with session.get(url, params=params) as resp:
            self._check_rate_limit(resp)
            if resp.status != 200:
                body = await resp.text()
                diag = _diagnose_status(resp.status, body)
                return f"Confluence search failed ({resp.status}): {diag}"

            data = await resp.json()

        results = data.get("results", [])
        if not results:
            return f"No Confluence pages found for: {query}"

        lines = []
        for r in results:
            content = r.get("content", r)
            title = content.get("title", "Untitled")
            page_id = content.get("id", "?")
            space_key = content.get("space", {}).get("key", "?")
            page_url = f"{self._base_url}/spaces/{space_key}/pages/{page_id}"
            excerpt = r.get("excerpt", "").strip()
            # Clean HTML from excerpt
            if excerpt:
                excerpt = BeautifulSoup(excerpt, "html.parser").get_text()[:150]

            lines.append(
                f"• **{title}** (id: {page_id}, space: {space_key})\n"
                f"  {excerpt}\n"
                f"  {page_url}"
            )

        return "\n\n".join(lines)

    @retry()
    async def read_page(self, page_id: str) -> str:
        """Fetch a Confluence page by ID, convert HTML body to plain text."""
        from .client import _diagnose_status

        session = await self._get_session()
        url = f"{self._base_url}/rest/api/content/{page_id}"
        params = {"expand": "body.storage,space"}

        async with session.get(url, params=params) as resp:
            self._check_rate_limit(resp)
            if resp.status != 200:
                body = await resp.text()
                diag = _diagnose_status(resp.status, body)
                return f"Failed to read page {page_id} ({resp.status}): {diag}"

            data = await resp.json()

        title = data.get("title", "Untitled")
        space_key = data.get("space", {}).get("key", "?")
        html_body = data.get("body", {}).get("storage", {}).get("value", "")

        # Convert HTML to readable text
        text = _html_to_text(html_body)

        # Truncate if too long
        if len(text) > MAX_PAGE_CHARS:
            text = text[:MAX_PAGE_CHARS] + "\n\n... (page truncated)"

        page_url = f"{self._base_url}/spaces/{space_key}/pages/{page_id}"
        return f"## {title}\nSpace: {space_key} | URL: {page_url}\n\n{text}"

    @retry()
    async def find_page_by_title(self, space_key: str, title: str) -> dict | None:
        """Find a page by exact title in a space. Returns page dict or None."""
        session = await self._get_session()
        url = f"{self._base_url}/rest/api/content"
        params = {
            "title": title,
            "spaceKey": space_key,
            "expand": "version",
            "limit": "1",
        }
        async with session.get(url, params=params) as resp:
            self._check_rate_limit(resp)
            if resp.status != 200:
                return None
            data = await resp.json()
            results = data.get("results", [])
            return results[0] if results else None

    @retry(max_retries=2)
    async def create_page(
        self,
        space_key: str,
        title: str,
        body_html: str,
        parent_page_id: str | None = None,
    ) -> dict | None:
        """Create a new Confluence page. Returns the created page dict or None."""
        session = await self._get_session()
        url = f"{self._base_url}/rest/api/content"
        payload: dict[str, Any] = {
            "type": "page",
            "title": title,
            "space": {"key": space_key},
            "body": {
                "storage": {
                    "value": body_html,
                    "representation": "storage",
                }
            },
        }
        if parent_page_id:
            payload["ancestors"] = [{"id": parent_page_id}]
        async with session.post(url, json=payload) as resp:
            self._check_rate_limit(resp)
            if resp.status in (200, 201):
                return await resp.json()
            body = await resp.text()
            log.error("Confluence create_page failed (%d): %s", resp.status, body[:300])
            return None

    @retry(max_retries=2)
    async def update_page(
        self, page_id: str, title: str, body_html: str, version_number: int,
    ) -> dict | None:
        """Update an existing Confluence page. Returns updated page dict or None."""
        session = await self._get_session()
        url = f"{self._base_url}/rest/api/content/{page_id}"
        payload = {
            "type": "page",
            "title": title,
            "body": {
                "storage": {
                    "value": body_html,
                    "representation": "storage",
                }
            },
            "version": {"number": version_number},
        }
        async with session.put(url, json=payload) as resp:
            self._check_rate_limit(resp)
            if resp.status == 200:
                return await resp.json()
            body = await resp.text()
            log.error("Confluence update_page failed (%d): %s", resp.status, body[:300])
            return None

    @retry()
    async def get_page_with_body(self, page_id: str) -> dict | None:
        """Fetch a page including its storage-format body and version info."""
        session = await self._get_session()
        url = f"{self._base_url}/rest/api/content/{page_id}"
        params = {"expand": "body.storage,version,space"}
        async with session.get(url, params=params) as resp:
            self._check_rate_limit(resp)
            if resp.status != 200:
                return None
            return await resp.json()

    @retry()
    async def get_child_pages(self, page_id: str) -> list[dict]:
        """List children of a page."""
        session = await self._get_session()
        url = f"{self._base_url}/rest/api/content/{page_id}/child/page"
        async with session.get(url, params={"limit": "100"}) as resp:
            self._check_rate_limit(resp)
            if resp.status != 200:
                return []
            data = await resp.json()
            return data.get("results", [])


def _html_to_text(html: str) -> str:
    """Convert Confluence storage format HTML to readable plain text."""
    soup = BeautifulSoup(html, "html.parser")

    # Remove script/style tags
    for tag in soup(["script", "style"]):
        tag.decompose()

    # Replace image tags with [Image: filename] placeholders
    image_count = 0
    # Handle Confluence <ac:image> tags
    for ac_img in soup.find_all("ac:image"):
        if image_count >= MAX_IMAGES_PER_PAGE:
            ac_img.decompose()
            continue
        filename = None
        ri_attach = ac_img.find("ri:attachment")
        if ri_attach:
            filename = ri_attach.get("ri:filename")
        if not filename:
            ri_url = ac_img.find("ri:url")
            if ri_url:
                url = ri_url.get("ri:value", "")
                filename = url.rsplit("/", 1)[-1] or url
        if filename:
            ac_img.replace_with(f"\n[Image: {filename}]\n")
            image_count += 1
        else:
            ac_img.decompose()

    # Handle standard <img> tags
    for img in soup.find_all("img"):
        if image_count >= MAX_IMAGES_PER_PAGE:
            img.decompose()
            continue
        src = img.get("src", "")
        if not src:
            img.decompose()
            continue
        filename = src.rsplit("/", 1)[-1].split("?")[0] or src
        img.replace_with(f"\n[Image: {filename}]\n")
        image_count += 1

    # Convert tables to simple format
    for table in soup.find_all("table"):
        rows = []
        for tr in table.find_all("tr"):
            cells = [td.get_text(strip=True) for td in tr.find_all(["td", "th"])]
            rows.append(" | ".join(cells))
        table.replace_with("\n".join(rows) + "\n")

    # Convert lists
    for li in soup.find_all("li"):
        li.insert_before("• ")

    text = soup.get_text(separator="\n")

    # Collapse multiple blank lines
    lines = [line.strip() for line in text.splitlines()]
    collapsed = []
    prev_blank = False
    for line in lines:
        if not line:
            if not prev_blank:
                collapsed.append("")
            prev_blank = True
        else:
            collapsed.append(line)
            prev_blank = False

    return "\n".join(collapsed).strip()
