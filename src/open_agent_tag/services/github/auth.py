"""GitHub App authentication: JWT signing and installation token management."""

from __future__ import annotations

import logging
import time
from typing import Any

import aiohttp
import jwt

log = logging.getLogger("open_agent_tag.github.auth")

# Installation tokens last 60 min; refresh at 50 min to avoid edge-case expiry.
_TOKEN_REFRESH_SECONDS = 50 * 60


class GitHubAppAuth:
    """Manages GitHub App JWT generation and installation token lifecycle.

    Usage:
        auth = GitHubAppAuth(app_id="12345", private_key=PEM_STRING, installation_id="67890")
        token = await auth.get_token()        # cached, auto-refreshes
        bot = await auth.get_bot_username()    # e.g. "my-app[bot]"
    """

    def __init__(self, app_id: str, private_key: str, installation_id: str) -> None:
        self._app_id = app_id
        # Env vars often encode newlines as literal \n — restore them.
        self._private_key = private_key.replace("\\n", "\n")
        self._installation_id = installation_id

        self._cached_token: str | None = None
        self._token_expires_at: float = 0.0
        self._bot_username: str | None = None
        self._bot_slug: str | None = None
        self._bot_user_id: int | None = None
        self._bot_email: str | None = None

    # ── JWT ────────────────────────────────────────────────────────────

    def _generate_jwt(self) -> str:
        """Create a short-lived RS256 JWT for GitHub App API calls."""
        now = int(time.time())
        payload = {
            "iat": now - 60,       # issued-at: 60s in the past to allow clock drift
            "exp": now + (10 * 60),  # expires in 10 minutes (GitHub max)
            "iss": self._app_id,
        }
        return jwt.encode(payload, self._private_key, algorithm="RS256")

    # ── Installation token ─────────────────────────────────────────────

    async def _refresh_installation_token(self) -> None:
        """Exchange a JWT for a fresh installation access token.

        Uses a standalone aiohttp request to avoid circular dependency
        with GitHubClient (which needs *this* class for auth).
        """
        app_jwt = self._generate_jwt()
        url = f"https://api.github.com/app/installations/{self._installation_id}/access_tokens"
        headers = {
            "Authorization": f"Bearer {app_jwt}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers) as resp:
                if resp.status != 201:
                    body = await resp.text()
                    raise RuntimeError(
                        f"Failed to create installation token (HTTP {resp.status}): {body[:300]}"
                    )
                data = await resp.json()

        self._cached_token = data["token"]
        self._token_expires_at = time.time() + _TOKEN_REFRESH_SECONDS
        log.info("GitHub App installation token refreshed (expires in ~50 min)")

    async def get_token(self) -> str:
        """Return a valid installation token, refreshing if needed."""
        if self._cached_token is None or time.time() >= self._token_expires_at:
            await self._refresh_installation_token()
        return self._cached_token  # type: ignore[return-value]

    # ── Bot identity ───────────────────────────────────────────────────

    async def get_bot_username(self) -> str:
        """Discover the bot's GitHub username (e.g. 'open-agent-tag-app[bot]').

        Called once at startup. Caches the result.
        """
        if self._bot_username is not None:
            return self._bot_username

        app_jwt = self._generate_jwt()
        url = "https://api.github.com/app"
        headers = {
            "Authorization": f"Bearer {app_jwt}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    raise RuntimeError(
                        f"Failed to get GitHub App info (HTTP {resp.status}): {body[:300]}"
                    )
                data = await resp.json()

        slug = data["slug"]
        self._bot_slug = slug
        self._bot_username = f"{slug}[bot]"
        log.info("GitHub App bot username: %s", self._bot_username)
        return self._bot_username

    async def get_bot_email(self) -> str:
        """Return the canonical noreply email for this App's bot account.

        Format: ``<bot_user_id>+<slug>[bot]@users.noreply.github.com``

        The numeric prefix is the **bot user ID** (a separate number from the
        App ID), which we discover via ``GET /users/<slug>[bot]``. This is the
        exact email format GitHub itself uses to attribute commits to App bots
        (e.g. ``49699333+dependabot[bot]@users.noreply.github.com``).

        Used by the Git Data API ``create_commit`` path so that even if a
        commit somehow leaked through with a different code path, the email
        would still resolve to the bot account on GitHub's side.

        Cached after first call. Requires the App's installation token, not
        the JWT — uses an authenticated REST call via the active session.
        """
        if self._bot_email is not None:
            return self._bot_email

        # Make sure slug is populated
        if self._bot_slug is None:
            await self.get_bot_username()

        bot_login = f"{self._bot_slug}[bot]"
        url = f"https://api.github.com/users/{bot_login}"
        token = await self.get_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    raise RuntimeError(
                        f"Failed to look up bot user {bot_login} (HTTP {resp.status}): {body[:300]}"
                    )
                data = await resp.json()

        self._bot_user_id = int(data["id"])
        self._bot_email = (
            f"{self._bot_user_id}+{self._bot_slug}[bot]@users.noreply.github.com"
        )
        log.info("GitHub App bot email resolved: %s", self._bot_email)
        return self._bot_email
