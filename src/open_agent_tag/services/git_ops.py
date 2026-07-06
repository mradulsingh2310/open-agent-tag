"""Git operations for the coding workflow — API-based commits and PRs.

Creates commits via the GitHub Git Data API so they are automatically
GPG-signed by the GitHub App identity ("Verified" badge).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import re

from open_agent_tag.services.github import FileChange, GitHubClient, MergeConflictError
from open_agent_tag.services.github.client import parse_github_url

log = logging.getLogger("open_agent_tag.git_ops")


class GitOpsError(Exception):
    """Raised when a git operation fails."""

    def __init__(self, command: str, stderr: str, returncode: int) -> None:
        self.command = command
        self.stderr = stderr
        self.returncode = returncode
        super().__init__(f"Command failed (rc={returncode}): {command}\n{stderr}")


class GitOpsService:
    """Git operations for the coding workflow using the GitHub REST API."""

    def __init__(self, github_client: GitHubClient) -> None:
        self._github = github_client

    # ── Subprocess helpers ────────────────────────────────────────────

    async def _run(
        self,
        *args: str,
        cwd: str,
        env_extra: dict[str, str] | None = None,
    ) -> str:
        """Run a subprocess and return stdout. Raises GitOpsError on failure."""
        env = os.environ.copy()
        if env_extra:
            env.update(env_extra)

        cmd_str = " ".join(args)
        log.debug("Running: %s (cwd=%s)", cmd_str, cwd)

        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout_bytes, stderr_bytes = await proc.communicate()
        stdout = stdout_bytes.decode().strip()
        stderr = stderr_bytes.decode().strip()

        if proc.returncode != 0:
            raise GitOpsError(cmd_str, stderr, proc.returncode)

        return stdout

    async def _git(self, *args: str, cwd: str) -> str:
        """Run a git command."""
        return await self._run("git", *args, cwd=cwd)

    # ── Read operations ──────────────────────────────────────────────

    async def get_branch_name(self, worktree_path: str) -> str:
        """Return the current branch name of the worktree."""
        return await self._git("rev-parse", "--abbrev-ref", "HEAD", cwd=worktree_path)

    async def get_status(self, worktree_path: str) -> str:
        """Return `git status --porcelain` output. Empty string means clean."""
        return await self._git("status", "--porcelain", cwd=worktree_path)

    async def get_current_sha(self, worktree_path: str) -> str:
        """Return the current HEAD commit SHA."""
        return await self._git("rev-parse", "HEAD", cwd=worktree_path)

    async def stage_all(self, worktree_path: str) -> None:
        """Stage all changes (new, modified, deleted)."""
        await self._git("add", "-A", cwd=worktree_path)

    # ── Owner/repo extraction ────────────────────────────────────────

    async def _get_owner_repo(self, worktree_path: str) -> tuple[str, str]:
        """Extract (owner, repo) from the worktree's origin remote URL."""
        url = await self._git("remote", "get-url", "origin", cwd=worktree_path)
        # Strip any x-access-token auth from URL before parsing
        clean_url = re.sub(r"x-access-token:[^@]+@", "", url)
        return parse_github_url(clean_url)

    # ── Collect changes from worktree ────────────────────────────────

    async def _collect_changes(self, worktree_path: str) -> list[FileChange]:
        """Read the worktree diff and build a list of FileChange objects."""
        await self.stage_all(worktree_path)
        porcelain = await self._git("status", "--porcelain", cwd=worktree_path)

        if not porcelain:
            return []

        changes: list[FileChange] = []

        for line in porcelain.splitlines():
            if len(line) < 4:
                continue

            status_code = line[:2].strip()
            file_path = line[3:]

            # Handle renames: "R  old -> new"
            if " -> " in file_path:
                old_path, file_path = file_path.split(" -> ", 1)
                # Delete the old path
                changes.append(FileChange(path=old_path, content=None))

            if status_code == "D":
                changes.append(FileChange(path=file_path, content=None))
                continue

            # Read the file content
            full_path = os.path.join(worktree_path, file_path)
            if not os.path.isfile(full_path):
                continue

            # Detect file permissions
            try:
                ls_output = await self._git(
                    "ls-files", "-s", file_path, cwd=worktree_path
                )
                mode = ls_output.split()[0] if ls_output else "100644"
            except GitOpsError:
                mode = "100644"

            # Read content — try text first, fall back to binary
            try:
                with open(full_path, "r", encoding="utf-8") as f:
                    content = f.read()
                changes.append(
                    FileChange(path=file_path, content=content, mode=mode)
                )
            except UnicodeDecodeError:
                with open(full_path, "rb") as f:
                    raw = f.read()
                b64 = base64.b64encode(raw).decode("ascii")
                changes.append(
                    FileChange(
                        path=file_path,
                        content=b64,
                        mode=mode,
                        encoding="base64",
                    )
                )

        return changes

    # ── API-based commit ─────────────────────────────────────────────

    async def commit_via_api(self, worktree_path: str, message: str) -> str:
        """Commit all worktree changes via the GitHub Git Data API.

        Returns the new commit SHA. The commit will be GPG-signed by the App.
        After committing, syncs the local worktree to match remote.
        """
        owner, repo = await self._get_owner_repo(worktree_path)
        branch = await self.get_branch_name(worktree_path)
        parent_sha = await self.get_current_sha(worktree_path)
        changes = await self._collect_changes(worktree_path)

        if not changes:
            raise GitOpsError("git status", "nothing to commit, working tree clean", 1)

        commit_sha = await self._github.commit_files_via_api(
            owner=owner,
            repo=repo,
            branch=branch,
            message=message,
            changes=changes,
            parent_sha=parent_sha,
        )

        # Sync local worktree to match remote after API commit
        await self._git("fetch", "origin", branch, cwd=worktree_path)
        await self._git("reset", "--hard", f"origin/{branch}", cwd=worktree_path)

        log.info("Committed %s via API in %s/%s", commit_sha[:8], owner, repo)
        return commit_sha

    # ── API-based PR creation ────────────────────────────────────────

    async def create_pr_via_api(
        self,
        worktree_path: str,
        title: str,
        body: str,
        base: str = "main",
        draft: bool = False,
    ) -> str:
        """Create a pull request via the GitHub REST API. Returns the PR URL."""
        owner, repo = await self._get_owner_repo(worktree_path)
        branch = await self.get_branch_name(worktree_path)

        pr_data = await self._github.create_pull_request(
            owner=owner,
            repo=repo,
            title=title,
            body=body,
            head=branch,
            base=base,
            draft=draft,
        )

        pr_url = pr_data["html_url"]
        log.info("Created PR: %s", pr_url)
        return pr_url

    # ── Pull ─────────────────────────────────────────────────────────

    async def pull(self, worktree_path: str) -> str:
        """Fetch and merge from remote. Returns status message."""
        branch = await self.get_branch_name(worktree_path)
        await self._git("fetch", "origin", branch, cwd=worktree_path)
        result = await self._git("merge", f"origin/{branch}", "--ff-only", cwd=worktree_path)
        return result or "Already up to date."

    # ── API-based merge (replaces the need for rebase) ───────────────

    async def merge_via_api(
        self,
        worktree_path: str,
        source_branch: str,
        commit_message: str | None = None,
    ) -> str:
        """Merge ``source_branch`` into the worktree's current branch via the API.

        This is the replacement for ``git rebase`` / ``git pull --rebase`` —
        it produces a real merge commit on the remote, signed by the bot
        identity, and then syncs the local worktree to match. No local
        commits are ever created, so the bot identity is preserved.

        Returns a human-readable status string. Raises GitOpsError on
        conflicts (so the MCP layer can surface a clean error to the agent
        with instructions for manual resolution).
        """
        owner, repo = await self._get_owner_repo(worktree_path)
        target_branch = await self.get_branch_name(worktree_path)

        if target_branch == source_branch:
            raise GitOpsError(
                "git_merge",
                f"Cannot merge branch '{source_branch}' into itself.",
                1,
            )

        try:
            merge_commit = await self._github.merge_branch(
                owner=owner,
                repo=repo,
                base=target_branch,
                head=source_branch,
                commit_message=commit_message,
            )
        except MergeConflictError as exc:
            raise GitOpsError(
                "git_merge",
                (
                    f"{exc}\n\n"
                    f"To resolve manually:\n"
                    f"  1. Run `git fetch origin {source_branch}` (allowed via Bash)\n"
                    f"  2. Inspect conflicts with `git diff origin/{source_branch}`\n"
                    f"  3. Edit the conflicting files in the worktree to resolve them\n"
                    f"  4. Call the `git_commit` MCP tool with a message describing the resolution"
                ),
                1,
            ) from exc

        if merge_commit is None:
            log.info(
                "Branch %s already up-to-date with %s in %s/%s",
                target_branch,
                source_branch,
                owner,
                repo,
            )
            return f"Already up to date — {target_branch} contains all of {source_branch}."

        # Sync local worktree to match the new remote state
        await self._git("fetch", "origin", target_branch, cwd=worktree_path)
        await self._git("reset", "--hard", f"origin/{target_branch}", cwd=worktree_path)

        merge_sha = merge_commit.get("sha", "?")[:8]
        log.info(
            "Merged %s into %s via API (%s) in %s/%s",
            source_branch,
            target_branch,
            merge_sha,
            owner,
            repo,
        )
        return (
            f"Merged {source_branch} into {target_branch} (verified merge commit {merge_sha}). "
            f"Local worktree synced."
        )
