"""Lucid MCP OAuth token manager with automatic refresh and token persistence.

Uses a stored refresh_token to obtain fresh access tokens on demand.
Persists rotated tokens to a JSON file so the refresh token survives
restarts without re-running the interactive OAuth setup.

Flow:
  1. First-ever setup: scripts/lucid_mcp_setup.py → stores tokens in .env
  2. First Open Agent Tag boot: reads from .env → refreshes → persists to cache file
  3. Subsequent boots: reads from cache file (has latest rotated tokens)
  4. Every refresh: writes new tokens to cache file immediately
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import aiohttp

log = logging.getLogger("open_agent_tag.lucid.oauth")

TOKEN_ENDPOINT = "https://mcp.lucid.app/oauth/token"
TOKEN_BUFFER_SECONDS = 300  # refresh 5 min before expiry


class LucidTokenManager:
    """Manages Lucid MCP OAuth tokens with automatic refresh and disk persistence."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        token_endpoint: str = TOKEN_ENDPOINT,
        token_cache_path: str | Path | None = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_token = refresh_token
        self._token_endpoint = token_endpoint
        self._access_token: str | None = None
        self._expires_at: float = 0.0
        self._session: aiohttp.ClientSession | None = None
        self._cache_path = Path(token_cache_path) if token_cache_path else None

        # Load cached tokens if available (overrides .env values)
        self._load_cache()

    def _load_cache(self) -> None:
        """Load persisted tokens from disk, overriding constructor values."""
        if not self._cache_path or not self._cache_path.exists():
            return
        try:
            data = json.loads(self._cache_path.read_text())
            cached_refresh = data.get("refresh_token")
            if cached_refresh:
                self._refresh_token = cached_refresh
                log.info("Loaded Lucid refresh token from cache: %s", self._cache_path)
        except (json.JSONDecodeError, OSError) as e:
            log.warning("Failed to read Lucid token cache: %s", e)

    def _save_cache(self) -> None:
        """Persist current tokens to disk for next startup."""
        if not self._cache_path:
            return
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_path.write_text(json.dumps({
                "refresh_token": self._refresh_token,
                "access_token": self._access_token,
                "expires_at_monotonic": self._expires_at,
                "saved_at": time.time(),
            }))
            log.debug("Persisted Lucid tokens to cache: %s", self._cache_path)
        except OSError as e:
            log.warning("Failed to write Lucid token cache: %s", e)

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    @property
    def current_token(self) -> str | None:
        """Return the cached access token (sync). None if not yet refreshed."""
        return self._access_token

    async def get_access_token(self) -> str:
        """Return a valid access token, refreshing if expired or near-expiry."""
        if self._access_token and time.monotonic() < self._expires_at:
            return self._access_token
        return await self._refresh()

    async def _refresh(self) -> str:
        """Exchange refresh_token for a new access_token."""
        log.info("Refreshing Lucid MCP access token...")
        session = await self._get_session()

        data = {
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "client_id": self._client_id,
        }
        if self._client_secret:
            data["client_secret"] = self._client_secret

        async with session.post(self._token_endpoint, data=data) as resp:
            if resp.status != 200:
                body = await resp.text()
                log.error("Token refresh failed (%d): %s", resp.status, body[:500])
                raise RuntimeError(f"Lucid token refresh failed ({resp.status}): {body[:500]}")

            tokens = await resp.json()

        self._access_token = tokens["access_token"]
        expires_in = tokens.get("expires_in", 3600)
        self._expires_at = time.monotonic() + expires_in - TOKEN_BUFFER_SECONDS

        # Update refresh token if a new one was issued (token rotation)
        new_refresh = tokens.get("refresh_token")
        if new_refresh:
            self._refresh_token = new_refresh
            log.info("Lucid refresh token rotated — persisting to cache")

        # Always persist after successful refresh
        self._save_cache()

        log.info("Lucid MCP access token refreshed (expires_in=%ds)", expires_in)
        return self._access_token

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
