"""Git and GitHub CLI operations for the coding workflow.

Provides commit, push, and PR creation capabilities used by the agent
after making code changes in a git worktree.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

log = logging.getLogger("strike.git_ops")


class GitOpsError(Exception):
    """Raised when a git or gh CLI operation fails."""

    def __init__(self, command: str, stderr: str, returncode: int) -> None:
        self.command = command
        self.stderr = stderr
        self.returncode = returncode
        super().__init__(f"Command failed (rc={returncode}): {command}\n{stderr}")


class GitOpsService:
    """Git and GitHub CLI operations for the coding workflow."""

    def __init__(self, github_token: str = "") -> None:
        self._github_token = github_token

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

    async def _ensure_auth_remote(self, worktree_path: str) -> None:
        """Update origin remote URL with GitHub token for authentication."""
        if not self._github_token:
            return
        try:
            url = await self._git("remote", "get-url", "origin", cwd=worktree_path)
            if url.startswith("https://github.com/") and "@github.com" not in url:
                auth_url = url.replace(
                    "https://github.com/",
                    f"https://x-access-token:{self._github_token}@github.com/",
                )
                await self._git("remote", "set-url", "origin", auth_url, cwd=worktree_path)
        except GitOpsError:
            pass  # If we can't get/set URL, proceed anyway

    async def _gh(self, *args: str, cwd: str) -> str:
        """Run a gh CLI command with GH_TOKEN set."""
        env_extra = {}
        if self._github_token:
            env_extra["GH_TOKEN"] = self._github_token
        return await self._run("gh", *args, cwd=cwd, env_extra=env_extra)

    # -- Read operations ---------------------------------------------------

    async def get_branch_name(self, worktree_path: str) -> str:
        """Return the current branch name of the worktree."""
        return await self._git("rev-parse", "--abbrev-ref", "HEAD", cwd=worktree_path)

    async def get_status(self, worktree_path: str) -> str:
        """Return `git status --porcelain` output. Empty string means clean."""
        return await self._git("status", "--porcelain", cwd=worktree_path)

    async def get_current_sha(self, worktree_path: str) -> str:
        """Return the current HEAD commit SHA."""
        return await self._git("rev-parse", "HEAD", cwd=worktree_path)

    # -- Write operations --------------------------------------------------

    async def stage_all(self, worktree_path: str) -> None:
        """Stage all changes (new, modified, deleted)."""
        await self._git("add", "-A", cwd=worktree_path)

    async def commit_changes(self, worktree_path: str, message: str) -> str:
        """Stage all and commit. Returns the new commit SHA.

        Raises GitOpsError if there is nothing to commit.
        """
        await self.stage_all(worktree_path)
        await self._git("commit", "-m", message, cwd=worktree_path)
        sha = await self.get_current_sha(worktree_path)
        log.info("Committed %s in %s", sha[:8], worktree_path)
        return sha

    async def push_branch(self, worktree_path: str, *, force: bool = False) -> None:
        """Push the current branch to origin."""
        await self._ensure_auth_remote(worktree_path)
        branch = await self.get_branch_name(worktree_path)
        args = ["push", "origin", branch]
        if force:
            args.insert(1, "--force-with-lease")
        await self._git(*args, cwd=worktree_path)
        log.info("Pushed %s", branch)

    async def commit_and_push(self, worktree_path: str, message: str) -> str:
        """Commit all changes and push. Returns commit SHA."""
        sha = await self.commit_changes(worktree_path, message)
        await self.push_branch(worktree_path)
        return sha

    async def create_pr(
        self,
        worktree_path: str,
        *,
        title: str,
        body: str,
        base: str = "main",
        draft: bool = False,
    ) -> str:
        """Create a pull request via `gh pr create`. Returns the PR URL."""
        args = [
            "pr",
            "create",
            "--title",
            title,
            "--body",
            body,
            "--base",
            base,
        ]
        if draft:
            args.append("--draft")

        pr_url = await self._gh(*args, cwd=worktree_path)
        log.info("Created PR: %s", pr_url)
        return pr_url

    async def commit_push_pr(
        self,
        worktree_path: str,
        *,
        commit_message: str,
        pr_title: str,
        pr_body: str,
        base: str = "main",
    ) -> str:
        """Full workflow: commit → push → create PR. Returns PR URL."""
        await self.commit_and_push(worktree_path, commit_message)
        return await self.create_pr(
            worktree_path,
            title=pr_title,
            body=pr_body,
            base=base,
        )
