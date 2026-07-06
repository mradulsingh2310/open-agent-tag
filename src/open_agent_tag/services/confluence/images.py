"""Confluence images mixin — image operations."""

from __future__ import annotations

import logging
from base64 import b64encode

import aiohttp
from bs4 import BeautifulSoup

from open_agent_tag.common.retry import retry

log = logging.getLogger("open_agent_tag.confluence.images")

MAX_IMAGES_PER_PAGE = 10
_IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
_MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB


class ConfluenceImagesMixin:
    """Mixin providing image operations."""

    @retry()
    async def list_confluence_images(self, page_id: str) -> str:
        """List images on a Confluence page (attachments + external URLs)."""
        from .client import _diagnose_status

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
                        images.append(f"{filename} (type: {media_type}, source: external URL)")
                for img_tag in soup.find_all("img"):
                    src = img_tag.get("src", "")
                    if src:
                        filename = src.rsplit("/", 1)[-1].split("?")[0] or src
                        media_type = _guess_media_type(src)
                        images.append(f"{filename} (type: {media_type}, source: external URL)")

        if not images:
            return f"No images found on page {page_id}."

        # Cap at MAX_IMAGES_PER_PAGE
        images = images[:MAX_IMAGES_PER_PAGE]
        lines = [f"{i + 1}. {img}" for i, img in enumerate(images)]
        return "\n".join(lines)

    @retry()
    async def fetch_confluence_image(self, page_id: str, filename: str) -> list[dict]:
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
                return [
                    {"type": "text", "text": f"Error: could not read page {page_id} to find image."}
                ]
            data = await resp.json()
            html = data.get("body", {}).get("storage", {}).get("value", "")

        ext_url = _find_external_image_url(html, filename)
        if ext_url:
            # Security: use a fresh session WITHOUT Confluence auth headers
            async with aiohttp.ClientSession() as clean_session:
                media_type = _guess_media_type(ext_url)
                return await _download_and_encode(clean_session, ext_url, media_type, filename)

        return [{"type": "text", "text": f"Image '{filename}' not found on page {page_id}."}]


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
        return [
            {
                "type": "text",
                "text": f"Cannot display '{filename}': SVG format is not supported by vision.",
            }
        ]

    try:
        async with session.get(url) as resp:
            if resp.status != 200:
                return [
                    {"type": "text", "text": f"Error downloading '{filename}': HTTP {resp.status}"}
                ]

            # Check Content-Length if available
            content_length = resp.headers.get("Content-Length")
            if content_length and int(content_length) > _MAX_IMAGE_BYTES:
                return [
                    {
                        "type": "text",
                        "text": f"Image '{filename}' is too large (>{_MAX_IMAGE_BYTES // (1024 * 1024)} MB).",
                    }
                ]

            data = await resp.read()

            if len(data) > _MAX_IMAGE_BYTES:
                return [
                    {
                        "type": "text",
                        "text": f"Image '{filename}' is too large (>{_MAX_IMAGE_BYTES // (1024 * 1024)} MB).",
                    }
                ]

            # Validate it looks like an image
            actual_type = resp.content_type or media_type
            if actual_type and not actual_type.startswith("image/"):
                return [
                    {"type": "text", "text": f"'{filename}' is not an image (type: {actual_type})."}
                ]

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
