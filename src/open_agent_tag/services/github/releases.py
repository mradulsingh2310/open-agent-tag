"""GitHub releases mixin — tags and release operations."""

from __future__ import annotations

import base64
import logging

log = logging.getLogger("open_agent_tag.github.releases")


class GitHubReleasesMixin:
    """Mixin providing release and tag operations."""

    async def list_tags(self, repo: str, per_page: int = 100) -> list[dict]:
        """List tags for a repo, most recent first."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/tags",
            per_page=str(per_page),
        )
        if status != 200:
            log.error(
                "Failed to list tags for %s: %s", repo, self._format_error(status, data, headers)
            )
            return []
        return data

    async def get_previous_tag(self, repo: str, current_tag: str) -> str | None:
        """Find the tag immediately before current_tag in the tag list."""
        tags = await self.list_tags(repo)
        tag_names = [t["name"] for t in tags]
        if current_tag not in tag_names:
            return tag_names[0] if tag_names else None
        idx = tag_names.index(current_tag)
        if idx + 1 < len(tag_names):
            return tag_names[idx + 1]
        return None

    async def compare_tags(self, repo: str, base: str, head: str) -> dict | None:
        """Get commits + files between two refs via the compare API."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/compare/{base}...{head}",
        )
        if status != 200:
            log.error(
                "Failed to compare %s...%s: %s",
                base,
                head,
                self._format_error(status, data, headers),
            )
            return None
        return data

    async def get_file_content_at_ref(self, repo: str, path: str, ref: str) -> str | None:
        """Read a file's content at a specific ref (tag/SHA). Returns decoded text or None."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/contents/{path}",
            ref=ref,
        )
        if status != 200:
            return None
        content_b64 = data.get("content", "")
        try:
            return base64.b64decode(content_b64).decode("utf-8", errors="replace")
        except Exception:
            return None
