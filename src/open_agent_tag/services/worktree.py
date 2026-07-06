"""Git worktree management for concurrent coding tasks.

Provides isolation between concurrent Slack threads by giving each task
its own worktree checked out from a shared bare/base repo clone.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

logger = logging.getLogger("open_agent_tag.worktree")

TokenProvider = Callable[[], Awaitable[str]]


async def _empty_token_provider() -> str:
    return ""


class WorktreeManager:
    """Manages git worktrees for concurrent coding tasks."""

    def __init__(
        self,
        *,
        base_repos: str = "/app/repos",
        worktree_root: str = "/app/worktrees",
        token_provider: TokenProvider | None = None,
    ) -> None:
        self.BASE_REPOS = base_repos
        self.WORKTREE_ROOT = worktree_root
        self._token_provider = token_provider or _empty_token_provider

    async def _get_token(self) -> str:
        return await self._token_provider()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _base_repo_dir(self, repo: str) -> str:
        return os.path.join(self.BASE_REPOS, repo)

    def _worktree_path(self, task_id: str, repo: str) -> str:
        return os.path.join(self.WORKTREE_ROOT, task_id, repo)

    async def _git(
        self,
        *args: str,
        cwd: str,
    ) -> tuple[int, str, str]:
        """Run a git command and return (returncode, stdout, stderr)."""
        cmd = ["git", *args]
        logger.debug("Running: %s (cwd=%s)", " ".join(cmd), cwd)

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await proc.communicate()
        stdout = stdout_bytes.decode()
        stderr = stderr_bytes.decode()

        if proc.returncode != 0:
            logger.warning(
                "git %s failed (rc=%d): %s",
                args[0],
                proc.returncode,
                stderr.strip(),
            )
        return proc.returncode, stdout, stderr

    async def _ensure_auth_remote(self, cwd: str) -> None:
        """Update origin remote URL with GitHub token for authentication."""
        token = await self._get_token()
        if not token:
            return
        # Get current remote URL
        rc, url, _ = await self._git("remote", "get-url", "origin", cwd=cwd)
        if rc != 0 or not url.strip():
            return
        url = url.strip()
        # Inject token if it's an HTTPS GitHub URL without auth
        if url.startswith("https://github.com/") and "@github.com" not in url:
            auth_url = url.replace(
                "https://github.com/",
                f"https://x-access-token:{token}@github.com/",
            )
            await self._git("remote", "set-url", "origin", auth_url, cwd=cwd)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def create_worktree(
        self,
        task_id: str,
        repo: str,
        *,
        branch: str | None = None,
        new_branch: str | None = None,
        from_pr: int | None = None,
    ) -> str:
        """Create a worktree and return its absolute path.

        Modes (in priority order):
        - ``from_pr``  – fetch the PR head ref and check it out.
        - ``branch``   – fetch and check out an existing remote branch.
        - ``new_branch`` – create a new branch from ``origin/main``.
        - (none)       – auto-generate a branch name from the task id.
        """
        base = self._base_repo_dir(repo)
        wt_path = self._worktree_path(task_id, repo)

        os.makedirs(os.path.dirname(wt_path), exist_ok=True)

        logger.info(
            "Creating worktree task_id=%s repo=%s path=%s",
            task_id,
            repo,
            wt_path,
        )

        if from_pr is not None:
            local_ref = f"pr-{from_pr}"
            await self._ensure_auth_remote(base)

            # Clean up stale worktree/branch from a previous review of the same PR
            if os.path.exists(wt_path):
                logger.info("Removing stale worktree at %s", wt_path)
                await self._git("worktree", "remove", wt_path, "--force", cwd=base)
                await self._git("worktree", "prune", cwd=base)
            # Delete stale local branch so fetch can recreate it
            await self._git("branch", "-D", local_ref, cwd=base)

            await self._git(
                "fetch",
                "origin",
                f"pull/{from_pr}/head:{local_ref}",
                cwd=base,
            )
            rc, out, err = await self._git(
                "worktree",
                "add",
                wt_path,
                local_ref,
                cwd=base,
            )
            if rc != 0:
                raise RuntimeError(f"Failed to create worktree from PR #{from_pr}: {err}")

        elif branch is not None:
            await self._ensure_auth_remote(base)
            await self._git("fetch", "origin", branch, cwd=base)
            rc, out, err = await self._git(
                "worktree",
                "add",
                wt_path,
                branch,
                cwd=base,
            )
            if rc != 0:
                raise RuntimeError(f"Failed to create worktree for branch {branch}: {err}")

        elif new_branch is not None:
            rc, out, err = await self._git(
                "worktree",
                "add",
                "-b",
                new_branch,
                wt_path,
                "origin/main",
                cwd=base,
            )
            if rc != 0:
                raise RuntimeError(f"Failed to create worktree with new branch {new_branch}: {err}")

        else:
            auto_branch = f"open-agent-tag/{task_id[:8]}"
            rc, out, err = await self._git(
                "worktree",
                "add",
                "-b",
                auto_branch,
                wt_path,
                "origin/main",
                cwd=base,
            )
            if rc != 0:
                raise RuntimeError(
                    f"Failed to create worktree with auto branch {auto_branch}: {err}"
                )

        logger.info("Worktree ready at %s", wt_path)
        return wt_path

    async def create_from_worktree(
        self,
        task_id: str,
        repo: str,
        source_worktree: str,
        new_branch: str | None = None,
    ) -> str:
        """Create a new worktree branched from an existing worktree's current state."""
        wt_path = self._worktree_path(task_id, repo)
        os.makedirs(os.path.dirname(wt_path), exist_ok=True)

        branch = new_branch or f"open-agent-tag/{task_id[:8]}"

        # Get current commit of source worktree
        _, source_ref, _ = await self._git("rev-parse", "HEAD", cwd=source_worktree)
        source_ref = source_ref.strip()

        # Create new worktree from that commit
        base = self._base_repo_dir(repo)
        rc, out, err = await self._git(
            "worktree",
            "add",
            "-b",
            branch,
            wt_path,
            source_ref,
            cwd=base,
        )
        if rc != 0:
            raise RuntimeError(f"Failed to create worktree from source: {err}")

        logger.info("Worktree ready at %s (branched from %s)", wt_path, source_worktree)
        return wt_path

    async def cleanup_worktree(self, task_id: str, repo: str) -> None:
        """Remove a single worktree for *repo* under *task_id*."""
        base = self._base_repo_dir(repo)
        wt_path = self._worktree_path(task_id, repo)

        logger.info("Cleaning up worktree %s", wt_path)

        # Best-effort git removal
        await self._git("worktree", "remove", wt_path, "--force", cwd=base)

        # Fallback: nuke the directory if it still exists
        if os.path.exists(wt_path):
            logger.warning("Directory still exists after git worktree remove, using shutil.rmtree")
            shutil.rmtree(wt_path, ignore_errors=True)

        await self._git("worktree", "prune", cwd=base)

    async def cleanup_task(self, task_id: str) -> None:
        """Remove ALL worktrees for a given *task_id*."""
        task_dir = os.path.join(self.WORKTREE_ROOT, task_id)

        if not os.path.isdir(task_dir):
            logger.debug("No task directory for %s, nothing to clean", task_id)
            return

        logger.info("Cleaning up all worktrees for task %s", task_id)

        for repo in os.listdir(task_dir):
            repo_path = os.path.join(task_dir, repo)
            if os.path.isdir(repo_path):
                await self.cleanup_worktree(task_id, repo)

        # Remove the task directory itself
        if os.path.exists(task_dir):
            shutil.rmtree(task_dir, ignore_errors=True)

    async def cleanup_stale(
        self,
        ttl_seconds: int = 3600,
        skip_task_ids: set[str] | None = None,
        session_manager=None,
    ) -> None:
        """Remove task directories based on max(mtime, session.last_activity).

        Args:
            ttl_seconds: Max idle time before cleanup.
            skip_task_ids: Task IDs to never clean up (active tasks).
            session_manager: SDKSessionManager to check session last_activity.
        """
        if not os.path.isdir(self.WORKTREE_ROOT):
            return

        now = time.time()
        skip = skip_task_ids or set()

        for entry in os.listdir(self.WORKTREE_ROOT):
            if entry in skip:
                continue  # Active task — never touch

            task_dir = os.path.join(self.WORKTREE_ROOT, entry)
            if not os.path.isdir(task_dir):
                continue

            # max(filesystem mtime, session last_activity)
            last_active = os.path.getmtime(task_dir)
            if session_manager is not None:
                session = session_manager.get_session(entry)
                if session:
                    last_active = max(last_active, session.last_activity)

            if now - last_active > ttl_seconds:
                logger.info(
                    "Stale task directory %s (age=%ds), removing",
                    entry,
                    int(now - last_active),
                )
                await self.cleanup_task(entry)

    async def list_active(self) -> list[dict[str, str]]:
        """Return metadata for every active worktree."""
        results: list[dict[str, str]] = []

        if not os.path.isdir(self.WORKTREE_ROOT):
            return results

        for task_id in os.listdir(self.WORKTREE_ROOT):
            task_dir = os.path.join(self.WORKTREE_ROOT, task_id)
            if not os.path.isdir(task_dir):
                continue
            for repo in os.listdir(task_dir):
                repo_path = os.path.join(task_dir, repo)
                if os.path.isdir(repo_path):
                    results.append(
                        {
                            "task_id": task_id,
                            "repo": repo,
                            "path": repo_path,
                        }
                    )

        return results
