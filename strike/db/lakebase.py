"""Databricks Lakebase OAuth token provider for SQLAlchemy connections."""

from __future__ import annotations

import logging
import threading
import time

from databricks.sdk import WorkspaceClient

log = logging.getLogger("strike.db.lakebase")


class LakebaseTokenProvider:
    """Fetches and caches Databricks Lakebase OAuth tokens.

    Tokens are refreshed when less than 5 minutes remain before expiry.
    Thread-safe via a simple lock.
    """

    def __init__(self, databricks_host: str, endpoint: str) -> None:
        self._client = WorkspaceClient(host=databricks_host)
        self._endpoint = endpoint
        self._token: str | None = None
        self._expires_at: float = 0.0
        self._lock = threading.Lock()

    def get_token(self) -> str:
        with self._lock:
            now = time.time()
            if self._token and now < self._expires_at - 300:  # 5 min buffer
                return self._token

            log.info("Refreshing Lakebase OAuth token for endpoint %s", self._endpoint)
            cred = self._client.postgres.generate_database_credential(self._endpoint)
            self._token = cred.token

            if cred.expire_time is not None:
                # protobuf Timestamp — convert to epoch seconds
                self._expires_at = cred.expire_time.seconds + cred.expire_time.nanos / 1e9
            else:
                self._expires_at = now + 3600

            log.info("Lakebase token refreshed, expires at %.0f", self._expires_at)
            return self._token
