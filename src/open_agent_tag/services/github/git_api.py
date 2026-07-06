"""GitHub Git Data API mixin — blobs, trees, commits, refs, and PRs via REST.

Commits created through this API are automatically GPG-signed by the
GitHub App identity, showing as "Verified" in the GitHub UI.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("open_agent_tag.github.git_api")

# GitHub API limit for blob creation
_MAX_BLOB_SIZE = 100 * 1024 * 1024  # 100 MB


class MergeConflictError(RuntimeError):
    """Raised when GitHub's /merges endpoint returns 409 — the branches
    have diverged in a way that requires manual conflict resolution.

    The agent should fetch the base branch locally, resolve conflicts in
    the worktree using Edit/Write, and then commit the resolution via the
    ``git_commit`` MCP tool.
    """


@dataclass
class FileChange:
    """Represents a single file change to commit via the API."""

    path: str
    content: str | bytes | None  # None = deleted file
    mode: str = "100644"  # 100644 (normal), 100755 (executable)
    encoding: str = "utf-8"  # "utf-8" for text, "base64" for binary


class GitHubGitAPIMixin:
    """Mixin providing Git Data API operations for signed commits."""

    # ── Low-level Git Data API ────────────────────────────────────────

    async def create_blob(
        self, owner: str, repo: str, content: str, encoding: str = "utf-8"
    ) -> str:
        """Create a blob and return its SHA."""
        status, data, headers = await self._api_post(
            f"/repos/{owner}/{repo}/git/blobs",
            json_body={"content": content, "encoding": encoding},
        )
        if status not in (200, 201):
            raise RuntimeError(
                f"Failed to create blob in {owner}/{repo}: {self._format_error(status, data, headers)}"
            )
        return data["sha"]

    async def create_tree(
        self,
        owner: str,
        repo: str,
        base_tree: str,
        tree_items: list[dict[str, Any]],
    ) -> str:
        """Create a tree and return its SHA.

        Each tree_item: {"path": str, "mode": str, "type": "blob", "sha": str|None}
        Use sha=None to delete a file.
        """
        status, data, headers = await self._api_post(
            f"/repos/{owner}/{repo}/git/trees",
            json_body={"base_tree": base_tree, "tree": tree_items},
        )
        if status not in (200, 201):
            raise RuntimeError(
                f"Failed to create tree in {owner}/{repo}: {self._format_error(status, data, headers)}"
            )
        return data["sha"]

    async def create_commit(
        self,
        owner: str,
        repo: str,
        message: str,
        tree_sha: str,
        parent_shas: list[str],
    ) -> str:
        """Create a commit and return its SHA.

        GitHub automatically GPG-signs commits created via this endpoint when
        the request is authenticated with a GitHub App installation token —
        the resulting commit shows a green "Verified" badge in the UI.

        We explicitly pass ``author`` and ``committer`` set to the bot's
        canonical noreply identity so the commit is unambiguously attributed
        to ``<slug>[bot]`` on GitHub's contribution graph. Omitting these
        fields would *also* default to the authenticated identity (the App),
        but being explicit defends against future refactors that might pass
        a user-to-server token instead of a server-to-server one.
        """
        bot_username = await self._auth.get_bot_username()
        bot_email = await self._auth.get_bot_email()
        identity = {"name": bot_username, "email": bot_email}

        status, data, headers = await self._api_post(
            f"/repos/{owner}/{repo}/git/commits",
            json_body={
                "message": message,
                "tree": tree_sha,
                "parents": parent_shas,
                "author": identity,
                "committer": identity,
            },
        )
        if status not in (200, 201):
            raise RuntimeError(
                f"Failed to create commit in {owner}/{repo}: {self._format_error(status, data, headers)}"
            )
        return data["sha"]

    async def update_ref(
        self,
        owner: str,
        repo: str,
        ref: str,
        sha: str,
        force: bool = False,
    ) -> None:
        """Update an existing ref (e.g. 'heads/my-branch') to point to sha."""
        status, data, headers = await self._api_patch(
            f"/repos/{owner}/{repo}/git/refs/{ref}",
            json_body={"sha": sha, "force": force},
        )
        if status != 200:
            raise RuntimeError(
                f"Failed to update ref {ref} in {owner}/{repo}: {self._format_error(status, data, headers)}"
            )

    async def create_ref(
        self, owner: str, repo: str, ref: str, sha: str
    ) -> None:
        """Create a new ref (e.g. 'refs/heads/my-branch') pointing to sha."""
        status, data, headers = await self._api_post(
            f"/repos/{owner}/{repo}/git/refs",
            json_body={"ref": ref, "sha": sha},
        )
        if status not in (200, 201):
            raise RuntimeError(
                f"Failed to create ref {ref} in {owner}/{repo}: {self._format_error(status, data, headers)}"
            )

    async def get_ref(self, owner: str, repo: str, ref: str) -> str:
        """Get the SHA a ref points to."""
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{repo}/git/ref/{ref}"
        )
        if status != 200:
            raise RuntimeError(
                f"Failed to get ref {ref} in {owner}/{repo}: {self._format_error(status, data, headers)}"
            )
        return data["object"]["sha"]

    # ── Branch merge ──────────────────────────────────────────────────

    async def merge_branch(
        self,
        owner: str,
        repo: str,
        base: str,
        head: str,
        commit_message: str | None = None,
    ) -> dict[str, Any] | None:
        """Merge ``head`` into ``base`` via the GitHub REST API.

        Wraps ``POST /repos/:owner/:repo/merges``. The merge commit is
        created on GitHub's side and signed with the App's identity, so
        it's both verified and bot-authored — no local git involved.

        Returns:
            The merge commit dict on success (HTTP 201).
            ``None`` if the branches were already up to date (HTTP 204).

        Raises:
            MergeConflictError: HTTP 409 — the merge has conflicts that
                require manual resolution. The agent should resolve them
                in the worktree and commit via ``git_commit``.
            RuntimeError: any other failure (404 missing branch, 422 etc.)
        """
        body: dict[str, Any] = {"base": base, "head": head}
        if commit_message:
            body["commit_message"] = commit_message

        status, data, headers = await self._api_post(
            f"/repos/{owner}/{repo}/merges",
            json_body=body,
        )

        if status == 201:
            return data
        if status == 204:
            return None
        if status == 409:
            raise MergeConflictError(
                f"Merge of {head} into {base} in {owner}/{repo} has conflicts "
                "that require manual resolution."
            )
        raise RuntimeError(
            f"Failed to merge {head} into {base} in {owner}/{repo}: "
            f"{self._format_error(status, data, headers)}"
        )

    # ── Pull Request creation ─────────────────────────────────────────

    async def create_pull_request(
        self,
        owner: str,
        repo: str,
        title: str,
        body: str,
        head: str,
        base: str,
        draft: bool = False,
    ) -> dict[str, Any]:
        """Create a pull request via REST API. Returns the PR response dict."""
        status, data, headers = await self._api_post(
            f"/repos/{owner}/{repo}/pulls",
            json_body={
                "title": title,
                "body": body,
                "head": head,
                "base": base,
                "draft": draft,
            },
        )
        if status not in (200, 201):
            raise RuntimeError(
                f"Failed to create PR in {owner}/{repo}: {self._format_error(status, data, headers)}"
            )
        return data

    # ── High-level orchestrator ───────────────────────────────────────

    async def commit_files_via_api(
        self,
        owner: str,
        repo: str,
        branch: str,
        message: str,
        changes: list[FileChange],
        parent_sha: str,
    ) -> str:
        """Commit file changes via the Git Data API (produces signed commits).

        Flow:
        1. Create blobs for each changed/added file (parallel)
        2. Build a tree with the new blob SHAs
        3. Create a commit pointing to the tree
        4. Update the branch ref to the new commit

        Returns the new commit SHA.
        """
        if not changes:
            raise ValueError("No changes to commit")

        # Validate file sizes
        for change in changes:
            if change.content is not None:
                size = len(change.content) if isinstance(change.content, bytes) else len(change.content.encode())
                if size > _MAX_BLOB_SIZE:
                    raise ValueError(
                        f"File {change.path} is {size / 1024 / 1024:.1f}MB — "
                        f"exceeds GitHub's 100MB blob limit"
                    )

        # 1. Get the current tree SHA from the parent commit
        parent_commit_status, parent_commit_data, _ = await self._api_get(
            f"/repos/{owner}/{repo}/git/commits/{parent_sha}"
        )
        if parent_commit_status != 200:
            raise RuntimeError(f"Failed to get parent commit {parent_sha}")
        base_tree = parent_commit_data["tree"]["sha"]

        # 2. Create blobs in parallel for non-deleted files
        async def _create_blob_for(change: FileChange) -> tuple[FileChange, str]:
            if isinstance(change.content, bytes):
                import base64
                content = base64.b64encode(change.content).decode("ascii")
                encoding = "base64"
            else:
                content = change.content
                encoding = "utf-8"
            sha = await self.create_blob(owner, repo, content, encoding)
            return change, sha

        blob_tasks = [
            _create_blob_for(c) for c in changes if c.content is not None
        ]
        blob_results = await asyncio.gather(*blob_tasks) if blob_tasks else []

        # Build blob SHA map
        blob_shas: dict[str, str] = {}
        for change, sha in blob_results:
            blob_shas[change.path] = sha

        # 3. Build tree items
        tree_items: list[dict[str, Any]] = []
        for change in changes:
            if change.content is None:
                # Deleted file: sha=null removes from tree
                tree_items.append({
                    "path": change.path,
                    "mode": change.mode,
                    "type": "blob",
                    "sha": None,
                })
            else:
                tree_items.append({
                    "path": change.path,
                    "mode": change.mode,
                    "type": "blob",
                    "sha": blob_shas[change.path],
                })

        # 4. Create tree
        tree_sha = await self.create_tree(owner, repo, base_tree, tree_items)

        # 5. Create commit (GitHub signs this!)
        commit_sha = await self.create_commit(
            owner, repo, message, tree_sha, [parent_sha]
        )
        log.info("Created signed commit %s in %s/%s", commit_sha[:8], owner, repo)

        # 6. Update branch ref (try PATCH first, fall back to POST for new branches)
        try:
            await self.update_ref(owner, repo, f"heads/{branch}", commit_sha)
        except RuntimeError:
            log.info("Branch %s not on remote, creating ref", branch)
            await self.create_ref(
                owner, repo, f"refs/heads/{branch}", commit_sha
            )

        return commit_sha
