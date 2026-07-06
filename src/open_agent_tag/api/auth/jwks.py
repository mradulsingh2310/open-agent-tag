"""JWKS key fetcher with in-memory cache for JumpCloud public keys."""

from __future__ import annotations

import time
from typing import Optional

import httpx
import structlog

log = structlog.get_logger("open_agent_tag.api.auth.jwks")


class JWKSCache:
    """Caches JumpCloud's JWKS public keys in memory.

    Refresh strategy:
    1. On first call: fetch keys
    2. On TTL expiry (default 1 hour): fetch fresh keys
    3. On key-not-found: fetch fresh keys (handles key rotation)
    """

    def __init__(
        self,
        jwks_url: str = "https://oauth.id.jumpcloud.com/.well-known/jwks.json",
        ttl_seconds: int = 3600,
    ):
        self.jwks_url = jwks_url
        self.ttl_seconds = ttl_seconds
        self._keys: dict[str, dict] = {}
        self._last_fetch: float = 0
        self._http_client: Optional[httpx.AsyncClient] = None

    async def get_key(self, kid: str) -> dict:
        """Get the public key for a given key ID (kid).

        Fetches fresh keys if:
        - Cache is empty (first call)
        - TTL has expired
        - Key ID not found (rotation happened)
        """
        if not self._keys or time.time() - self._last_fetch > self.ttl_seconds:
            await self._fetch_keys()

        if kid not in self._keys:
            # Key rotation may have happened — try one fresh fetch
            await self._fetch_keys()

        if kid not in self._keys:
            raise KeyError(f"Key ID '{kid}' not found in JWKS after refresh")

        return self._keys[kid]

    async def _fetch_keys(self) -> None:
        """Fetch JWKS from JumpCloud and populate cache."""
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=10)

        log.info("jwks.fetching", url=self.jwks_url)
        response = await self._http_client.get(self.jwks_url)
        response.raise_for_status()
        raw = response.json()

        self._keys = {
            key["kid"]: key
            for key in raw.get("keys", [])
            if "kid" in key
        }
        self._last_fetch = time.time()
        log.info("jwks.fetched", key_count=len(self._keys))

    async def close(self) -> None:
        """Close the underlying HTTP client on app shutdown."""
        if self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None
