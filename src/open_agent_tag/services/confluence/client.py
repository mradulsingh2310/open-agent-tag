"""Confluence Cloud REST API base client with core functionality."""

from __future__ import annotations

import logging
from base64 import b64encode

import aiohttp

from open_agent_tag.common.config import Settings
from open_agent_tag.common.retry import RateLimitError, retry

log = logging.getLogger("open_agent_tag.confluence")


class ConfluenceClientBase:
    """Base Confluence client with core HTTP and authentication logic."""

    def __init__(self, config: Settings) -> None:
        self._base_url = config.confluence_base_url.rstrip("/")
        self._auth_header = (
            "Basic "
            + b64encode(
                f"{config.confluence_email}:{config.confluence_api_token}".encode()
            ).decode()
        )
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

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    @staticmethod
    def _check_rate_limit(resp: aiohttp.ClientResponse) -> None:
        """Raise RateLimitError on HTTP 429."""
        if resp.status == 429:
            retry_after = float(resp.headers.get("Retry-After", 5))
            raise RateLimitError("Confluence 429", retry_after=retry_after)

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
