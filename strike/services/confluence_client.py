"""Confluence Cloud CQL search + page read via REST API."""

from __future__ import annotations

import logging
from base64 import b64encode
from typing import Any

import aiohttp
from bs4 import BeautifulSoup

from strike.retry import RateLimitError, retry
from strike.utils.config import Settings

log = logging.getLogger("strike.confluence")

MAX_PAGE_CHARS = 6000
MAX_IMAGES_PER_PAGE = 10

_IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
_MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB


class ConfluenceClient:
    def __init__(self, config: Settings) -> None:
        self._base_url = config.confluence_base_url.rstrip("/")
        self._auth_header = "Basic " + b64encode(
            f"{config.confluence_email}:{config.confluence_api_token}".encode()
        ).decode()
        self._session: aiohttp.ClientSession | None = None
        self._verified = False

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={
                    "Authorization": self._auth_header,
                    "Accept": "application/json",
                }
            )
        return self._session

    @retry()
    async def verify(self) -> bool:
        """Verify Confluence credentials by hitting the current-user endpoint.

        Returns True if auth succeeds, False otherwise. Logs diagnostics.
        """
        session = await self._get_session()
        url = f"{self._base_url}/rest/api/user/current"
        try:
            async with session.get(url) as resp:
                self._check_rate_limit(resp)
                if resp.status == 200:
                    data = await resp.json()
                    user = data.get("displayName", data.get("username", "unknown"))
                    log.info("Confluence auth OK — connected as %s", user)
                    self._verified = True
                    return True
                body = await resp.text()
                log.error(
                    "Confluence auth FAILED (HTTP %d): %s",
                    resp.status,
                    _diagnose_status(resp.status, body),
                )
                return False
        except Exception as e:
            log.error("Confluence auth FAILED — could not reach server: %s", e)
            return False

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    @staticmethod
    def _check_rate_limit(resp: aiohttp.ClientResponse) -> None:
        """Raise RateLimitError on HTTP 429."""
        if resp.status == 429:
            retry_after = float(resp.headers.get("Retry-After", 5))
            raise RateLimitError("Confluence 429", retry_after=retry_after)

    # ── Search ────────────────────────────────────────────────────────

    @retry()
    async def search(
        self, query: str, space: str | None = None, limit: int = 10
    ) -> str:
        """Search Confluence using CQL. Returns titles + excerpts + URLs."""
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

    # ── Read Page ─────────────────────────────────────────────────────

    @retry()
    async def read_page(self, page_id: str) -> str:
        """Fetch a Confluence page by ID, convert HTML body to plain text."""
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

    # ── Write / Publish ─────────────────────────────────────────────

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

    # ── Image Tools ────────────────────────────────────────────────

    @retry()
    async def list_confluence_images(self, page_id: str) -> str:
        """List images on a Confluence page (attachments + external URLs)."""
        session = await self._get_session()
        images: list[str] = []

        # 1. Fetch image attachments via API
        url = f"{self._base_url}/rest/api/content/{page_id}/child/attachment"
        params = {"limit": "50", "expand": "metadata.mediaType"}
        async with session.get(url, params=params) as resp:
            self._check_rate_limit(resp)
            if resp.status == 200:
                data = await resp.json()
                for att in data.get("results", []):
                    media_type = att.get("metadata", {}).get("mediaType", "")
                    if media_type not in _IMAGE_MIME_TYPES:
                        continue
                    title = att.get("title", "unknown")
                    size = att.get("extensions", {}).get("fileSize", 0)
                    size_kb = round(size / 1024, 1) if size else 0
                    images.append(
                        f"{title} (type: {media_type}, size: {size_kb} KB, source: attachment)"
                    )
            else:
                body = await resp.text()
                diag = _diagnose_status(resp.status, body)
                return f"Failed to list attachments for page {page_id} ({resp.status}): {diag}"

        # 2. Parse page HTML for external image URLs
        page_url = f"{self._base_url}/rest/api/content/{page_id}"
        async with session.get(page_url, params={"expand": "body.storage"}) as resp:
            self._check_rate_limit(resp)
            if resp.status == 200:
                data = await resp.json()
                html = data.get("body", {}).get("storage", {}).get("value", "")
                soup = BeautifulSoup(html, "html.parser")
                for ac_img in soup.find_all("ac:image"):
                    ri_url = ac_img.find("ri:url")
                    if ri_url:
                        ext_url = ri_url.get("ri:value", "")
                        filename = ext_url.rsplit("/", 1)[-1] or ext_url
                        media_type = _guess_media_type(ext_url)
                        images.append(
                            f"{filename} (type: {media_type}, source: external URL)"
                        )
                for img_tag in soup.find_all("img"):
                    src = img_tag.get("src", "")
                    if src:
                        filename = src.rsplit("/", 1)[-1].split("?")[0] or src
                        media_type = _guess_media_type(src)
                        images.append(
                            f"{filename} (type: {media_type}, source: external URL)"
                        )

        if not images:
            return f"No images found on page {page_id}."

        # Cap at MAX_IMAGES_PER_PAGE
        images = images[:MAX_IMAGES_PER_PAGE]
        lines = [f"{i+1}. {img}" for i, img in enumerate(images)]
        return "\n".join(lines)

    @retry()
    async def fetch_confluence_image(
        self, page_id: str, filename: str
    ) -> list[dict]:
        """Fetch a single image from a Confluence page. Returns Anthropic content blocks."""
        session = await self._get_session()

        # 1. Try attachment API
        url = f"{self._base_url}/rest/api/content/{page_id}/child/attachment"
        params = {"filename": filename}
        async with session.get(url, params=params) as resp:
            self._check_rate_limit(resp)
            if resp.status == 200:
                data = await resp.json()
                results = data.get("results", [])
                if results:
                    att = results[0]
                    download_path = att.get("_links", {}).get("download", "")
                    media_type = att.get("metadata", {}).get("mediaType", "image/png")
                    if download_path:
                        download_url = f"{self._base_url}{download_path}"
                        return await _download_and_encode(
                            session, download_url, media_type, filename
                        )

        # 2. Fall back to external URL from page HTML
        page_url = f"{self._base_url}/rest/api/content/{page_id}"
        async with session.get(page_url, params={"expand": "body.storage"}) as resp:
            self._check_rate_limit(resp)
            if resp.status != 200:
                return [{"type": "text", "text": f"Error: could not read page {page_id} to find image."}]
            data = await resp.json()
            html = data.get("body", {}).get("storage", {}).get("value", "")

        ext_url = _find_external_image_url(html, filename)
        if ext_url:
            # Security: use a fresh session WITHOUT Confluence auth headers
            async with aiohttp.ClientSession() as clean_session:
                media_type = _guess_media_type(ext_url)
                return await _download_and_encode(
                    clean_session, ext_url, media_type, filename
                )

        return [{"type": "text", "text": f"Image '{filename}' not found on page {page_id}."}]


def _diagnose_status(status: int, body: str) -> str:
    """Return a human-readable diagnosis for common Confluence HTTP errors."""
    if status == 401:
        return (
            "Authentication failed. The Confluence API token is likely expired "
            "or incorrect. Regenerate it at "
            "https://id.atlassian.com/manage-profile/security/api-tokens "
            "and update CONFLUENCE_API_TOKEN in .env."
        )
    if status == 403:
        return (
            "Permission denied. The authenticated user does not have access "
            "to this resource. Check that the Confluence account has read "
            "access to the target space/page."
        )
    if status == 404:
        return "Resource not found. The page ID or search endpoint may be incorrect."
    if status == 429:
        return "Rate limited by Confluence. Try again in a few seconds."
    return body[:300]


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


# ── Image Helpers ──────────────────────────────────────────────────


@retry()
async def _download_and_encode(
    session: aiohttp.ClientSession,
    url: str,
    media_type: str,
    filename: str,
) -> list[dict]:
    """Download an image and return Anthropic content blocks (text + base64 image)."""
    # Reject SVG — unsupported by Claude vision
    if "svg" in media_type.lower():
        return [{"type": "text", "text": f"Cannot display '{filename}': SVG format is not supported by vision."}]

    try:
        async with session.get(url) as resp:
            if resp.status != 200:
                return [{"type": "text", "text": f"Error downloading '{filename}': HTTP {resp.status}"}]

            # Check Content-Length if available
            content_length = resp.headers.get("Content-Length")
            if content_length and int(content_length) > _MAX_IMAGE_BYTES:
                return [{"type": "text", "text": f"Image '{filename}' is too large (>{_MAX_IMAGE_BYTES // (1024*1024)} MB)."}]

            data = await resp.read()

            if len(data) > _MAX_IMAGE_BYTES:
                return [{"type": "text", "text": f"Image '{filename}' is too large (>{_MAX_IMAGE_BYTES // (1024*1024)} MB)."}]

            # Validate it looks like an image
            actual_type = resp.content_type or media_type
            if actual_type and not actual_type.startswith("image/"):
                return [{"type": "text", "text": f"'{filename}' is not an image (type: {actual_type})."}]

            # Use actual content type from response if available
            if actual_type and actual_type.startswith("image/"):
                media_type = actual_type

            encoded = b64encode(data).decode()
            return [
                {"type": "text", "text": f"Image: {filename}"},
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": encoded,
                    },
                },
            ]
    except Exception as e:
        log.exception("Failed to download image %s", filename)
        return [{"type": "text", "text": f"Error downloading '{filename}': {e}"}]


def _find_external_image_url(html: str, filename: str) -> str | None:
    """Search page HTML for an external image URL matching the given filename."""
    soup = BeautifulSoup(html, "html.parser")

    # Check <ac:image><ri:url> tags
    for ac_img in soup.find_all("ac:image"):
        ri_url = ac_img.find("ri:url")
        if ri_url:
            url = ri_url.get("ri:value", "")
            url_filename = url.rsplit("/", 1)[-1]
            if url_filename == filename or filename in url:
                return url

    # Check <img> tags
    for img in soup.find_all("img"):
        src = img.get("src", "")
        src_filename = src.rsplit("/", 1)[-1].split("?")[0]
        if src_filename == filename or filename in src:
            return src

    return None


def _guess_media_type(url: str) -> str:
    """Guess image MIME type from URL extension."""
    url_lower = url.lower().split("?")[0]
    if url_lower.endswith(".png"):
        return "image/png"
    if url_lower.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if url_lower.endswith(".gif"):
        return "image/gif"
    if url_lower.endswith(".webp"):
        return "image/webp"
    if url_lower.endswith(".svg"):
        return "image/svg+xml"
    return "image/png"  # default fallback
