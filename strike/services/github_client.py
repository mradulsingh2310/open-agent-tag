"""GitHub REST API client for PR discovery and inspection."""

from __future__ import annotations

import base64
import logging
import re
from typing import Any

import aiohttp

from strike.utils.config import RepoConfig

log = logging.getLogger("strike.github")

MAX_PATCH_CHARS = 8_000
MAX_DIFF_TOTAL_CHARS = 24_000
MAX_FILE_LINES = 500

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


class GitHubClient:
    """Thin wrapper around the GitHub REST API for PR operations."""

    def __init__(self, repos: list[RepoConfig], token: str) -> None:
        self._token = token
        self._repo_map: dict[str, tuple[str, str]] = {}
        for r in repos:
            try:
                self._repo_map[r.name] = parse_github_url(r.url)
            except ValueError:
                log.warning("Skipping repo %s — cannot parse GitHub URL: %s", r.name, r.url)
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                }
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def _resolve(self, repo_name: str) -> tuple[str, str]:
        """Resolve a friendly repo name to (owner, slug)."""
        result = self._repo_map.get(repo_name)
        if not result:
            raise KeyError(
                f"Unknown repo '{repo_name}'. Known repos: {', '.join(self._repo_map)}"
            )
        return result

    # ── API helpers ────────────────────────────────────────────────────

    async def _api_get(self, path: str, **params) -> tuple[int, Any, dict[str, str]]:
        """GET from GitHub API, returning (status, json_body, headers)."""
        session = await self._get_session()
        url = f"https://api.github.com{path}"
        async with session.get(url, params=params) as resp:
            headers = dict(resp.headers)
            if resp.status == 200:
                return resp.status, await resp.json(), headers
            body = await resp.text()
            log.error("GitHub API %s returned %d: %s", path, resp.status, body[:300])
            return resp.status, body, headers

    def _format_error(self, status: int, body: Any, headers: dict[str, str]) -> str:
        if status == 401:
            return "GitHub authentication failed. Check that GITHUB_TOKEN is valid."
        if status == 403:
            remaining = headers.get("X-RateLimit-Remaining", "?")
            return f"GitHub API forbidden. Rate-limit remaining: {remaining}. Token may lack required scopes."
        if status == 404:
            return "Not found on GitHub. The repo or PR may not exist, or the token lacks access."
        return f"GitHub API error ({status}): {str(body)[:300]}"

    # ── Public methods ─────────────────────────────────────────────────

    async def list_open_prs(
        self, repo: str, keyword: str | None = None
    ) -> str:
        """List open PRs, optionally filtered by keyword in title/body."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls",
            state="open",
            per_page="30",
            sort="updated",
            direction="desc",
        )
        if status != 200:
            return self._format_error(status, data, headers)

        all_prs: list[dict] = data
        log.info("GitHub API returned %d open PRs for %s/%s", len(all_prs), owner, slug)

        prs = all_prs
        if keyword:
            kw = keyword.lower()
            prs = [
                p for p in all_prs
                if kw in (p.get("title") or "").lower()
                or kw in (p.get("body") or "").lower()
            ]
            log.info("Keyword filter '%s' narrowed %d PRs to %d", keyword, len(all_prs), len(prs))

        if not prs:
            if keyword and all_prs:
                # Tell the agent there ARE open PRs, just not matching this keyword
                titles = "\n".join(
                    f"  • PR #{p['number']}: {p['title']}" for p in all_prs[:10]
                )
                return (
                    f"No open PRs matching '{keyword}' in {repo}, "
                    f"but there are {len(all_prs)} open PRs. "
                    f"Try a broader keyword or no keyword. Recent PRs:\n{titles}"
                )
            return f"No open pull requests in {repo}."

        lines = []
        for p in prs:
            updated = (p.get("updated_at") or "")[:10]
            draft_tag = " [DRAFT]" if p.get("draft") else ""
            lines.append(
                f"• *PR #{p['number']}*{draft_tag}: {p['title']}\n"
                f"  Author: {p['user']['login']} | Branch: {p['head']['ref']} | Updated: {updated}\n"
                f"  {p['html_url']}"
            )
        return "\n\n".join(lines)

    async def get_pr(self, repo: str, pr_number: int) -> str:
        """Get detailed info about a specific PR."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls/{pr_number}"
        )
        if status != 200:
            return self._format_error(status, data, headers)

        body = (data.get("body") or "(no description)")
        if len(body) > 2000:
            body = body[:2000] + "\n... (description truncated)"

        labels = ", ".join(l["name"] for l in data.get("labels", [])) or "none"

        return (
            f"*PR #{data['number']}*: {data['title']}\n"
            f"Author: {data['user']['login']} | State: {data['state']} | Branch: {data['head']['ref']}\n"
            f"Labels: {labels} | +{data.get('additions', 0)}/−{data.get('deletions', 0)} across {data.get('changed_files', 0)} files\n"
            f"URL: {data['html_url']}\n\n"
            f"*Description:*\n{body}"
        )

    async def get_pr_diff(
        self, repo: str, pr_number: int, path_filter: str | None = None
    ) -> str:
        """Get the file-level diff for a PR."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls/{pr_number}/files",
            per_page="100",
        )
        if status != 200:
            return self._format_error(status, data, headers)

        files: list[dict] = data
        if path_filter:
            filt = path_filter.lower()
            files = [f for f in files if filt in f["filename"].lower()]

        if not files:
            suffix = f" matching '{path_filter}'" if path_filter else ""
            return f"No changed files{suffix} in PR #{pr_number}."

        lines = []
        total_chars = 0
        for f in files:
            patch = f.get("patch", "(binary or too large)")
            if len(patch) > MAX_PATCH_CHARS:
                patch = patch[:MAX_PATCH_CHARS] + "\n... (patch truncated)"

            entry = (
                f"--- {f['filename']} ({f['status']}, +{f.get('additions', 0)}/−{f.get('deletions', 0)})\n"
                f"{patch}"
            )
            total_chars += len(entry)
            if total_chars > MAX_DIFF_TOTAL_CHARS:
                lines.append(
                    f"\n... ({len(files) - len(lines)} more files omitted, total diff too large)"
                )
                break
            lines.append(entry)

        return "\n\n".join(lines)

    async def read_pr_file(
        self, repo: str, pr_number: int, path: str
    ) -> str:
        """Read a file from the PR's head branch."""
        owner, slug = self._resolve(repo)

        # First get the PR to find the head SHA
        status, pr_data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls/{pr_number}"
        )
        if status != 200:
            return self._format_error(status, pr_data, headers)

        head_sha = pr_data["head"]["sha"]

        # Now fetch the file at that ref
        status, file_data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/contents/{path}",
            ref=head_sha,
        )
        if status != 200:
            return self._format_error(status, file_data, headers)

        content_b64 = file_data.get("content", "")
        try:
            raw = base64.b64decode(content_b64).decode("utf-8", errors="replace")
        except Exception:
            return f"Could not decode file {path} — it may be a binary file."

        file_lines = raw.splitlines()
        if len(file_lines) > MAX_FILE_LINES:
            file_lines = file_lines[:MAX_FILE_LINES]
            truncated = True
        else:
            truncated = False

        numbered = [f"{i + 1:>4} | {line}" for i, line in enumerate(file_lines)]
        result = f"File: {path} (from PR #{pr_number}, ref {head_sha[:8]})\n\n" + "\n".join(numbered)
        if truncated:
            result += f"\n\n... (truncated at {MAX_FILE_LINES} lines)"
        return result
