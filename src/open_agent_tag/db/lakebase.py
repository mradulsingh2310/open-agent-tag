"""Databricks Lakebase OAuth token provider for SQLAlchemy connections."""

from __future__ import annotations

import json
import logging
import threading
import time
from base64 import urlsafe_b64decode

from databricks.sdk import WorkspaceClient

log = logging.getLogger("open_agent_tag.db.lakebase")


class LakebaseTokenProvider:
    """Fetches and caches Databricks Lakebase OAuth tokens.

    Tokens are refreshed when less than 5 minutes remain before expiry.
    Thread-safe via a simple lock.
    """

    def __init__(self, databricks_host: str, endpoint: str) -> None:
        self._client = WorkspaceClient(host=databricks_host)
        self._endpoint = endpoint
        self._token: str | None = None
        self._username: str | None = None
        self._expires_at: float = 0.0
        self._lock = threading.Lock()

    @property
    def username(self) -> str | None:
        """The Postgres username matching the token identity (populated after first get_token)."""
        return self._username

    def get_token(self) -> str:
        with self._lock:
            now = time.time()
            if self._token and now < self._expires_at - 300:  # 5 min buffer
                return self._token

            log.info("Refreshing Lakebase OAuth token for endpoint %s", self._endpoint)
            cred = self._client.postgres.generate_database_credential(self._endpoint)
            self._token = cred.token

            # Extract username from JWT `sub` claim — this is the identity
            # (email for users, client ID for service principals) that must
            # match the Postgres connection username.
            self._username = _extract_jwt_subject(cred.token)

            if cred.expire_time is not None:
                self._expires_at = cred.expire_time.seconds + cred.expire_time.nanos / 1e9
            else:
                self._expires_at = now + 3600

            log.info(
                "Lakebase token refreshed (user=%s, expires_at=%.0f)",
                self._username,
                self._expires_at,
            )
            return self._token


def _extract_jwt_subject(token: str) -> str | None:
    """Extract the `sub` claim from a JWT without verifying the signature."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (4 - len(payload) % 4)
        claims = json.loads(urlsafe_b64decode(payload))
        return claims.get("sub")
    except Exception:
        return None
