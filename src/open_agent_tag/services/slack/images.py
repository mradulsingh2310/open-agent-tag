"""Slack image handling mixin — fetch images from Slack messages."""

from __future__ import annotations

import logging
import os
from base64 import b64encode

from slack_sdk.errors import SlackApiError

from open_agent_tag.common.retry import RateLimitError, retry

log = logging.getLogger("open_agent_tag.slack_context.images")

_IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


class SlackImagesMixin:
    """Mixin providing Slack image download and encoding for vision."""

    @retry()
    async def fetch_image(self, file_id: str) -> list[dict]:
        """Fetch a Slack image by file ID. Returns Anthropic content blocks.

        Always fetches a fresh download URL via files.info since Slack
        url_private_download URLs expire.
        """
        max_bytes = self._settings.max_image_bytes

        # 1. Get file metadata for fresh download URL
        try:
            resp = await self._bot_client.files_info(file=file_id)
        except SlackApiError as e:
            if e.response.status_code == 429:
                retry_after = float(e.response.headers.get("Retry-After", 5))
                raise RateLimitError("Slack files.info 429", retry_after=retry_after)
            return [{"type": "text", "text": f"Failed to get file info: {e.response['error']}"}]

        file_info = resp.get("file", {})
        filename = file_info.get("name", file_id)
        mimetype = file_info.get("mimetype", "")
        file_size = file_info.get("size", 0)

        # Validate it's an image
        if mimetype not in _IMAGE_MIME_TYPES:
            if "svg" in mimetype.lower():
                return [
                    {
                        "type": "text",
                        "text": f"Cannot display '{filename}': SVG format is not supported by vision.",
                    }
                ]
            return [
                {
                    "type": "text",
                    "text": f"File '{filename}' is not a supported image type (got: {mimetype}).",
                }
            ]

        # Size check
        if file_size > max_bytes:
            return [
                {
                    "type": "text",
                    "text": f"Image '{filename}' is too large ({file_size // (1024 * 1024)} MB > {max_bytes // (1024 * 1024)} MB limit).",
                }
            ]

        download_url = file_info.get("url_private_download")
        if not download_url:
            return [{"type": "text", "text": f"No download URL available for '{filename}'."}]

        # 2. Download with bot token auth
        session = await self._get_aio_session()
        try:
            headers = {"Authorization": f"Bearer {self._bot_token}"}
            async with session.get(download_url, headers=headers) as http_resp:
                if http_resp.status != 200:
                    return [
                        {
                            "type": "text",
                            "text": f"Error downloading '{filename}': HTTP {http_resp.status}",
                        }
                    ]

                data = await http_resp.read()
                if len(data) > max_bytes:
                    return [
                        {
                            "type": "text",
                            "text": f"Image '{filename}' is too large (>{max_bytes // (1024 * 1024)} MB).",
                        }
                    ]

                encoded = b64encode(data).decode()
                return [
                    {"type": "text", "text": f"Image: {filename}"},
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": mimetype,
                            "data": encoded,
                        },
                    },
                ]
        except Exception as e:
            log.exception("Failed to download Slack image %s", filename)
            return [{"type": "text", "text": f"Error downloading '{filename}': {e}"}]

    @retry()
    async def fetch_file(self, file_id: str, save_dir: str = ".") -> str:
        """Download any Slack file and save it to a local directory.

        Returns the saved file path on success, or an error message.
        """
        max_bytes = self._settings.max_image_bytes  # reuse 5MB limit

        try:
            resp = await self._bot_client.files_info(file=file_id)
        except SlackApiError as e:
            if e.response.status_code == 429:
                retry_after = float(e.response.headers.get("Retry-After", 5))
                raise RateLimitError("Slack files.info 429", retry_after=retry_after)
            return f"Failed to get file info: {e.response['error']}"

        file_info = resp.get("file", {})
        filename = file_info.get("name", file_id)
        file_size = file_info.get("size", 0)

        if file_size > max_bytes:
            return f"File '{filename}' is too large ({file_size // (1024 * 1024)} MB > {max_bytes // (1024 * 1024)} MB limit)."

        download_url = file_info.get("url_private_download")
        if not download_url:
            return f"No download URL available for '{filename}'."

        session = await self._get_aio_session()
        try:
            headers = {"Authorization": f"Bearer {self._bot_token}"}
            async with session.get(download_url, headers=headers) as http_resp:
                if http_resp.status != 200:
                    return f"Error downloading '{filename}': HTTP {http_resp.status}"

                data = await http_resp.read()
                if len(data) > max_bytes:
                    return f"File '{filename}' is too large (>{max_bytes // (1024 * 1024)} MB)."

                os.makedirs(save_dir, exist_ok=True)
                save_path = os.path.join(save_dir, filename)
                with open(save_path, "wb") as f:
                    f.write(data)

                return save_path
        except Exception as e:
            log.exception("Failed to download Slack file %s", filename)
            return f"Error downloading '{filename}': {e}"
