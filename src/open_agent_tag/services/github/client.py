"""GitHub REST API base client with core functionality."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

import aiohttp

from open_agent_tag.common.config import RepoConfig
from open_agent_tag.common.retry import RateLimitError, retry

if TYPE_CHECKING:
    from open_agent_tag.services.github.auth import GitHubAppAuth

log = logging.getLogger("open_agent_tag.github")

# ── URL parsing ───────────────────────────────────────────────────────

_HTTPS_RE = re.compile(r"https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?$")
_SSH_RE = re.compile(r"git@github\.com:([^/]+)/([^/]+?)(?:\.git)?$")


def parse_github_url(url: str) -> tuple[str, str]:
    """Extract (owner, repo) from a GitHub HTTPS or SSH URL."""
    for pattern in (_HTTPS_RE, _SSH_RE):
        m = pattern.match(url)
        if m:
            return m.group(1), m.group(2)
    raise ValueError(f"Cannot parse GitHub owner/repo from URL: {url}")


class GitHubClientBase:
    """Base GitHub client with core HTTP and authentication logic."""

    def __init__(self, repos: list[RepoConfig], auth: GitHubAppAuth) -> None:
        from open_agent_tag.services.github.auth import GitHubAppAuth as _Auth

        if not isinstance(auth, _Auth):
            raise TypeError("GitHubClientBase requires a GitHubAppAuth instance")
        self._auth = auth
        self._repo_map: dict[str, tuple[str, str]] = {}
        self._slug_to_name: dict[str, str] = {}
        for r in repos:
            try:
                self._repo_map[r.name] = parse_github_url(r.url)
            except ValueError:
                log.warning("Skipping repo %s — cannot parse GitHub URL: %s", r.name, r.url)
            for s in (s.strip() for s in r.slug.split(",") if s.strip()):
                self._slug_to_name[s.lower()] = r.name
        self._session: aiohttp.ClientSession | None = None

    async def _get_token(self) -> str:
        return await self._auth.get_token()

    async def _get_session(self) -> aiohttp.ClientSession:
        token = await self._get_token()
        if self._session is not None and not self._session.closed:
            # Update auth header with fresh token
            self._session.headers.update({"Authorization": f"Bearer {token}"})
            return self._session
        self._session = aiohttp.ClientSession(
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            }
        )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def _resolve(self, repo_name: str) -> tuple[str, str]:
        """Resolve a friendly repo name or 'owner/slug' to (owner, slug)."""
        result = self._repo_map.get(repo_name)
        if result:
            return result
        # Case-insensitive fallback
        lower = repo_name.lower()
        for name, val in self._repo_map.items():
            if name.lower() == lower:
                return val
        if "/" in repo_name:
            for owner, slug in self._repo_map.values():
                if f"{owner}/{slug}".lower() == lower:
                    return owner, slug
        raise KeyError(f"Unknown repo '{repo_name}'. Known repos: {', '.join(self._repo_map)}")

    def resolve_by_slug(self, full_name: str) -> str | None:
        """Reverse lookup: GitHub 'owner/repo' slug → friendly repo name (case-insensitive)."""
        return self._slug_to_name.get(full_name.lower())

    @retry()
    async def _api_get(self, path: str, **params) -> tuple[int, Any, dict[str, str]]:
        """GET from GitHub API, returning (status, json_body, headers)."""
        session = await self._get_session()
        url = f"https://api.github.com{path}"
        async with session.get(url, params=params) as resp:
            headers = dict(resp.headers)
            if resp.status == 429:
                retry_after = float(resp.headers.get("Retry-After", 5))
                raise RateLimitError(f"GitHub 429 on {path}", retry_after=retry_after)
            if resp.status == 200:
                return resp.status, await resp.json(), headers
            body = await resp.text()
            log.error("GitHub API %s returned %d: %s", path, resp.status, body[:300])
            return resp.status, body, headers

    @retry()
    async def _api_post(self, path: str, json_body: dict | list | None = None) -> tuple[int, Any, dict[str, str]]:
        """POST to GitHub API, returning (status, json_body, headers)."""
        session = await self._get_session()
        url = f"https://api.github.com{path}"
        async with session.post(url, json=json_body) as resp:
            headers = dict(resp.headers)
            if resp.status == 429:
                retry_after = float(resp.headers.get("Retry-After", 5))
                raise RateLimitError(f"GitHub 429 on {path}", retry_after=retry_after)
            if resp.status in (200, 201):
                return resp.status, await resp.json(), headers
            body = await resp.text()
            log.error("GitHub API POST %s returned %d: %s", path, resp.status, body[:300])
            return resp.status, body, headers

    @retry()
    async def _api_patch(self, path: str, json_body: dict | None = None) -> tuple[int, Any, dict[str, str]]:
        """PATCH to GitHub API, returning (status, json_body, headers)."""
        session = await self._get_session()
        url = f"https://api.github.com{path}"
        async with session.patch(url, json=json_body) as resp:
            headers = dict(resp.headers)
            if resp.status == 429:
                retry_after = float(resp.headers.get("Retry-After", 5))
                raise RateLimitError(f"GitHub 429 on {path}", retry_after=retry_after)
            if resp.status == 200:
                return resp.status, await resp.json(), headers
            body = await resp.text()
            log.error("GitHub API PATCH %s returned %d: %s", path, resp.status, body[:300])
            return resp.status, body, headers

    @retry()
    async def _api_delete(self, path: str) -> tuple[int, Any, dict[str, str]]:
        """DELETE to GitHub API, returning (status, body, headers)."""
        session = await self._get_session()
        url = f"https://api.github.com{path}"
        async with session.delete(url) as resp:
            headers = dict(resp.headers)
            if resp.status == 429:
                retry_after = float(resp.headers.get("Retry-After", 5))
                raise RateLimitError(f"GitHub 429 on {path}", retry_after=retry_after)
            if resp.status in (200, 204):
                data = await resp.json() if resp.status == 200 else None
                return resp.status, data, headers
            body = await resp.text()
            log.error("GitHub API DELETE %s returned %d: %s", path, resp.status, body[:300])
            return resp.status, body, headers

    async def get_user(self, username: str) -> dict | None:
        """Fetch a GitHub user's public profile (includes email if public)."""
        status, body, _ = await self._api_get(f"/users/{username}")
        if status == 200:
            return body
        return None

    def _format_error(self, status: int, body: Any, headers: dict[str, str]) -> str:
        if status == 401:
            return "GitHub authentication failed. Check that GitHub App credentials are valid."
        if status == 403:
            remaining = headers.get("X-RateLimit-Remaining", "?")
            return f"GitHub API forbidden. Rate-limit remaining: {remaining}. App may lack required permissions."
        if status == 404:
            return "Not found on GitHub. The repo or PR may not exist, or the App lacks access."
        return f"GitHub API error ({status}): {str(body)[:300]}"
