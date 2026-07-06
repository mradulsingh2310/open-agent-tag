"""GitHub PRs mixin — pull request operations."""

from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any

log = logging.getLogger("open_agent_tag.github.prs")

MAX_FILE_LINES = 500


class GitHubPRsMixin:
    """Mixin providing pull request operations."""

    async def list_open_prs(self, repo: str, keyword: str | None = None) -> str:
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
                p
                for p in all_prs
                if kw in (p.get("title") or "").lower() or kw in (p.get("body") or "").lower()
            ]
            log.info("Keyword filter '%s' narrowed %d PRs to %d", keyword, len(all_prs), len(prs))

        if not prs:
            if keyword and all_prs:
                titles = "\n".join(f"  • PR #{p['number']}: {p['title']}" for p in all_prs[:10])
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
        status, data, headers = await self._api_get(f"/repos/{owner}/{slug}/pulls/{pr_number}")
        if status != 200:
            return self._format_error(status, data, headers)

        body = data.get("body") or "(no description)"

        labels = ", ".join(l["name"] for l in data.get("labels", [])) or "none"

        return (
            f"*PR #{data['number']}*: {data['title']}\n"
            f"Author: {data['user']['login']} | State: {data['state']} | Branch: {data['head']['ref']}\n"
            f"Labels: {labels} | +{data.get('additions', 0)}/−{data.get('deletions', 0)} across {data.get('changed_files', 0)} files\n"
            f"URL: {data['html_url']}\n\n"
            f"*Description:*\n{body}"
        )

    async def get_pr_diff(self, repo: str, pr_number: int, path_filter: str | None = None) -> str:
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
        for f in files:
            patch = f.get("patch", "(binary or too large)")
            entry = (
                f"--- {f['filename']} ({f['status']}, +{f.get('additions', 0)}/−{f.get('deletions', 0)})\n"
                f"{patch}"
            )
            lines.append(entry)

        return "\n\n".join(lines)

    async def read_pr_file(self, repo: str, pr_number: int, path: str) -> str:
        """Read a file from the PR's head branch."""
        owner, slug = self._resolve(repo)

        # First get the PR to find the head SHA
        status, pr_data, headers = await self._api_get(f"/repos/{owner}/{slug}/pulls/{pr_number}")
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
        result = f"File: {path} (from PR #{pr_number}, ref {head_sha[:8]})\n\n" + "\n".join(
            numbered
        )
        if truncated:
            result += f"\n\n... (truncated at {MAX_FILE_LINES} lines)"
        return result

    async def get_pr_files_list(self, repo: str, pr_number: int) -> list[dict]:
        """Get the raw file list for a PR."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls/{pr_number}/files",
            per_page="100",
        )
        if status != 200:
            return []
        return data

    async def list_user_prs(self, repo: str, author: str, state: str = "open") -> list[dict]:
        """List PRs by a specific author. Returns raw GitHub API PR dicts."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls",
            state=state,
            per_page="30",
            sort="updated",
            direction="desc",
        )
        if status != 200:
            return []
        return [p for p in data if p.get("user", {}).get("login") == author]

    async def get_pr_raw(self, repo: str, pr_number: int) -> dict | None:
        """Get raw PR data dict from GitHub API."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(f"/repos/{owner}/{slug}/pulls/{pr_number}")
        if status != 200:
            return None
        return data

    async def update_pr(self, repo: str, pr_number: int, *, title: str | None = None, body: str | None = None) -> dict | None:
        """Update PR title and/or description."""
        owner, slug = self._resolve(repo)
        payload = {}
        if title is not None:
            payload["title"] = title
        if body is not None:
            payload["body"] = body
        if not payload:
            return None
        status, data, headers = await self._api_patch(
            f"/repos/{owner}/{slug}/pulls/{pr_number}",
            json_body=payload,
        )
        if status != 200:
            return None
        return data

    async def remove_label(self, repo: str, pr_number: int, label: str) -> bool:
        """Remove a label from a PR/issue. Returns True if removed."""
        owner, slug = self._resolve(repo)
        status, _, _ = await self._api_delete(
            f"/repos/{owner}/{slug}/issues/{pr_number}/labels/{label}",
        )
        return status == 200

    async def get_pr_commits(self, repo: str, pr_number: int) -> list[dict]:
        """Get list of commits in a PR."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls/{pr_number}/commits",
            per_page="100",
        )
        if status != 200:
            return []
        return data

    async def merge_pr(
        self,
        repo: str,
        pr_number: int,
        strategy: str,
        commit_title: str | None = None,
        commit_message: str | None = None,
        sha: str | None = None,
    ) -> dict:
        """Merge a PR via GitHub API. Returns {"merged": bool, "message": str, "sha": str}."""
        owner, slug = self._resolve(repo)
        payload: dict[str, Any] = {}

        method_map = {"merge": "merge", "squash": "squash", "rebase": "rebase"}
        payload["merge_method"] = method_map.get(strategy, "merge")

        if commit_title:
            payload["commit_title"] = commit_title
        if commit_message:
            payload["commit_message"] = commit_message
        if sha:
            payload["sha"] = sha

        session = await self._get_session()
        url = f"https://api.github.com/repos/{owner}/{slug}/pulls/{pr_number}/merge"
        async with session.put(url, json=payload) as resp:
            data = await resp.json()
            if resp.status == 200:
                return {"merged": True, "message": data.get("message", ""), "sha": data.get("sha", "")}
            return {"merged": False, "message": data.get("message", str(data)), "sha": ""}

    async def compare_commits(self, repo: str, base: str, head: str) -> dict:
        """Compare two commits. Returns raw GitHub comparison response."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/compare/{base}...{head}",
        )
        if status != 200:
            return {"files": []}
        return data

    async def get_prs_for_commits(self, repo: str, shas: list[str]) -> list[dict]:
        """Map commit SHAs to merged PRs (deduplicated, preserving order)."""
        owner, slug = self._resolve(repo)
        seen_pr_numbers: set[int] = set()
        prs: list[dict] = []
        batch_size = 10
        for i in range(0, len(shas), batch_size):
            batch = shas[i : i + batch_size]
            tasks = [self._api_get(f"/repos/{owner}/{slug}/commits/{sha}/pulls") for sha in batch]
            results = await asyncio.gather(*tasks)
            for status, data, headers in results:
                if status != 200 or not isinstance(data, list):
                    continue
                for pr in data:
                    if pr.get("merged_at") and pr["number"] not in seen_pr_numbers:
                        seen_pr_numbers.add(pr["number"])
                        prs.append(pr)
            remaining = headers.get("X-RateLimit-Remaining", "")
            if remaining and int(remaining) < 50:
                log.warning("GitHub rate limit low (%s remaining), pausing", remaining)
                await asyncio.sleep(2)
        return prs
