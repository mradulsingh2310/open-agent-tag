"""Shadow git snapshot engine for file state tracking.

Uses a separate git repository (shadow repo) to capture working tree state
at step boundaries during the agentic coding loop. Inspired by OpenCode's
snapshot system.

The shadow repo lives at ~/.open-agent-tag/snapshots/<hash>/ and uses plumbing
git commands (write-tree, read-tree, checkout-index) to create lightweight
tree objects without commits or branches.

Design:
  - Never touches the user's .git directory
  - Uses --git-dir and --work-tree to isolate operations
  - Tree objects are lightweight (no commit overhead)
  - Garbage collected periodically (git gc --prune=7.days)
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import structlog

log = structlog.get_logger("open_agent_tag.snapshot")

SNAPSHOT_BASE_DIR = Path.home() / ".open-agent-tag" / "snapshots"


@dataclass
class Patch:
    """A set of files changed between a snapshot and the current state."""

    hash: str
    files: list[str] = field(default_factory=list)


@dataclass
class FileDiffInfo:
    """Per-file diff information between two snapshots."""

    path: str
    status: str  # "added" | "modified" | "deleted"
    additions: int = 0
    deletions: int = 0
    language: str | None = None
    old_content: str | None = None
    new_content: str | None = None


class SnapshotService:
    """Shadow git repository for capturing working tree state.

    Each worktree gets its own shadow git repo. All git operations use
    --git-dir (shadow) and --work-tree (actual worktree) to keep them
    isolated from the user's real git repo.
    """

    def __init__(self, worktree_path: str) -> None:
        self._worktree = worktree_path
        # Deterministic shadow dir from worktree path
        path_hash = hashlib.sha256(worktree_path.encode()).hexdigest()[:16]
        self._gitdir = str(SNAPSHOT_BASE_DIR / path_hash)
        self._initialized = False

    @property
    def gitdir(self) -> str:
        return self._gitdir

    @property
    def worktree(self) -> str:
        return self._worktree

    # ── Core operations ───────────────────────────────────────────────

    async def track(self) -> str | None:
        """Capture the current working tree state as a tree object.

        Returns the tree hash (SHA-1) or None on failure.
        """
        try:
            await self._ensure_init()
            await self._add()
            result = await self._run_git(["write-tree"])
            if result is None:
                return None
            tree_hash = result.strip()
            if tree_hash:
                log.debug("snapshot.track", worktree=self._worktree, hash=tree_hash[:12])
            return tree_hash or None
        except Exception:
            log.warning("snapshot.track_failed", worktree=self._worktree, exc_info=True)
            return None

    async def patch(self, from_hash: str) -> Patch:
        """Get list of files changed between a snapshot and current state.

        Args:
            from_hash: Tree hash from a previous track() call.

        Returns:
            Patch with the snapshot hash and list of changed file paths.
        """
        try:
            await self._add()
            result = await self._run_git(
                ["diff", "--no-ext-diff", "--name-only", from_hash, "--", "."]
            )
            if result is None:
                return Patch(hash=from_hash)
            files = [
                os.path.join(self._worktree, f.strip())
                for f in result.strip().split("\n")
                if f.strip()
            ]
            return Patch(hash=from_hash, files=files)
        except Exception:
            log.warning("snapshot.patch_failed", from_hash=from_hash[:12], exc_info=True)
            return Patch(hash=from_hash)

    async def diff_full(self, from_hash: str, to_hash: str) -> list[FileDiffInfo]:
        """Get per-file diff information between two snapshots.

        Returns a list of FileDiffInfo with status, line counts,
        and optionally before/after content.
        """
        try:
            # Get file statuses
            name_status = await self._run_git(
                ["diff", "--no-ext-diff", "--name-status", from_hash, to_hash, "--", "."]
            )
            if not name_status or not name_status.strip():
                return []

            # Get line counts
            numstat = await self._run_git(
                ["diff", "--no-ext-diff", "--numstat", from_hash, to_hash, "--", "."]
            )
            line_counts: dict[str, tuple[int, int]] = {}
            if numstat:
                for line in numstat.strip().split("\n"):
                    parts = line.split("\t")
                    if len(parts) >= 3:
                        adds = int(parts[0]) if parts[0] != "-" else 0
                        dels = int(parts[1]) if parts[1] != "-" else 0
                        line_counts[parts[2]] = (adds, dels)

            result: list[FileDiffInfo] = []
            for line in name_status.strip().split("\n"):
                if not line.strip():
                    continue
                parts = line.split("\t")
                if len(parts) < 2:
                    continue
                git_status = parts[0].strip()
                filepath = parts[1].strip()

                status = _git_status_to_string(git_status)
                adds, dels = line_counts.get(filepath, (0, 0))
                language = _infer_language(filepath)

                result.append(
                    FileDiffInfo(
                        path=os.path.join(self._worktree, filepath),
                        status=status,
                        additions=adds,
                        deletions=dels,
                        language=language,
                    )
                )

            return result
        except Exception:
            log.warning(
                "snapshot.diff_full_failed",
                from_hash=from_hash[:12],
                to_hash=to_hash[:12],
                exc_info=True,
            )
            return []

    async def restore(self, tree_hash: str) -> bool:
        """Restore all files to the state of a snapshot.

        Note: Does NOT delete newly-created files. Use revert_files()
        for full undo including deletions.
        """
        try:
            result = await self._run_raw(
                ["git", "-c", "core.longpaths=true", "-c", "core.symlinks=true"]
                + self._git_args(["read-tree", tree_hash])
            )
            if result is None:
                return False
            await self._run_raw(
                ["git", "-c", "core.longpaths=true", "-c", "core.symlinks=true"]
                + self._git_args(["checkout-index", "-a", "-f"])
            )
            log.info("snapshot.restore", hash=tree_hash[:12])
            return True
        except Exception:
            log.warning("snapshot.restore_failed", hash=tree_hash[:12], exc_info=True)
            return False

    async def revert_files(self, patches: list[Patch]) -> int:
        """Revert files to their state at each patch's snapshot.

        For each file in the patches:
          - If file existed in snapshot: git checkout <hash> -- <file>
          - If file did NOT exist: delete it (was newly created)

        Returns the number of files reverted.
        """
        reverted = 0
        seen: set[str] = set()

        for patch in patches:
            for filepath in patch.files:
                if filepath in seen:
                    continue
                seen.add(filepath)

                rel_path = os.path.relpath(filepath, self._worktree)

                # Check if file existed in the snapshot tree FIRST
                ls_result = await self._run_git(
                    ["ls-tree", patch.hash, "--", rel_path],
                    check=False,
                )

                if ls_result and ls_result.strip():
                    # File existed in snapshot — restore it
                    result = await self._run_raw(
                        ["git"] + self._git_args(["checkout", patch.hash, "--", rel_path]),
                        check=False,
                    )
                    if result is not None:
                        reverted += 1
                else:
                    # File did NOT exist in snapshot — it was newly created, delete it
                    try:
                        os.unlink(filepath)
                        reverted += 1
                    except OSError:
                        pass

        log.info("snapshot.revert", files_reverted=reverted, total_files=len(seen))
        return reverted

    async def cleanup(self) -> None:
        """Garbage collect the shadow git repo."""
        try:
            await self._run_git(["gc", "--prune=7.days"], check=False)
            log.debug("snapshot.cleanup", gitdir=self._gitdir)
        except Exception:
            log.warning("snapshot.cleanup_failed", exc_info=True)

    # ── Internal helpers ──────────────────────────────────────────────

    async def _ensure_init(self) -> None:
        """Initialize the shadow git repo if needed."""
        if self._initialized:
            return

        gitdir_path = Path(self._gitdir)
        if not gitdir_path.exists():
            gitdir_path.mkdir(parents=True, exist_ok=True)
            await self._run_raw(
                ["git", "init"],
                env={
                    **os.environ,
                    "GIT_DIR": self._gitdir,
                    "GIT_WORK_TREE": self._worktree,
                },
            )
            # Configure for robustness
            for key, value in [
                ("core.autocrlf", "false"),
                ("core.longpaths", "true"),
                ("core.symlinks", "true"),
                ("core.fsmonitor", "false"),
            ]:
                await self._run_raw(
                    ["git", "--git-dir", self._gitdir, "config", key, value],
                    check=False,
                )
            log.info("snapshot.init", gitdir=self._gitdir, worktree=self._worktree)

        await self._sync_exclude()
        self._initialized = True

    async def _sync_exclude(self) -> None:
        """Sync the user's .gitignore rules to the shadow repo."""
        # Copy the user's .git/info/exclude if it exists
        user_gitdir = os.path.join(self._worktree, ".git")
        if os.path.isdir(user_gitdir):
            user_exclude = os.path.join(user_gitdir, "info", "exclude")
            shadow_info = os.path.join(self._gitdir, "info")
            if os.path.exists(user_exclude):
                os.makedirs(shadow_info, exist_ok=True)
                shutil.copy2(user_exclude, os.path.join(shadow_info, "exclude"))

    async def _add(self) -> None:
        """Stage all files in the shadow repo."""
        await self._sync_exclude()
        await self._run_raw(
            [
                "git",
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.longpaths=true",
                "-c",
                "core.symlinks=true",
            ]
            + self._git_args(["add", "."]),
        )

    def _git_args(self, cmd: list[str]) -> list[str]:
        """Build git args with --git-dir and --work-tree."""
        return ["--git-dir", self._gitdir, "--work-tree", self._worktree] + cmd

    async def _run_git(self, cmd: list[str], *, check: bool = True) -> str | None:
        """Run a git command with shadow repo args. Returns stdout text."""
        full_cmd = ["git"] + self._git_args(cmd)
        return await self._run_raw(full_cmd, check=check)

    async def _run_raw(
        self,
        cmd: list[str],
        *,
        check: bool = True,
        env: dict | None = None,
    ) -> str | None:
        """Run a subprocess command. Returns stdout or None on failure."""
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._worktree,
                env=env,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            if check and proc.returncode != 0:
                log.debug(
                    "snapshot.git_error",
                    cmd=cmd[:4],
                    returncode=proc.returncode,
                    stderr=stderr.decode()[:200] if stderr else "",
                )
                return None
            return stdout.decode() if stdout else ""
        except asyncio.TimeoutError:
            log.warning("snapshot.git_timeout", cmd=cmd[:4])
            return None
        except FileNotFoundError:
            log.warning("snapshot.git_not_found")
            return None


# ── Utilities ─────────────────────────────────────────────────────────────


def _git_status_to_string(status_char: str) -> str:
    """Convert git diff --name-status character to human-readable status."""
    mapping = {
        "A": "added",
        "D": "deleted",
        "M": "modified",
        "R": "modified",  # renamed
        "C": "added",  # copied
        "T": "modified",  # type change
    }
    return mapping.get(status_char[0], "modified")


_LANGUAGE_MAP = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".cpp": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".swift": "swift",
    ".kt": "kotlin",
    ".scala": "scala",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "bash",
    ".sql": "sql",
    ".html": "html",
    ".css": "css",
    ".scss": "scss",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".xml": "xml",
    ".md": "markdown",
    ".rst": "restructuredtext",
    ".txt": "text",
    ".dockerfile": "dockerfile",
    ".tf": "terraform",
    ".vue": "vue",
    ".svelte": "svelte",
}


def _infer_language(filepath: str) -> str | None:
    """Infer programming language from file extension."""
    _, ext = os.path.splitext(filepath.lower())
    if ext:
        return _LANGUAGE_MAP.get(ext)
    # Check basename for Dockerfile, Makefile, etc.
    basename = os.path.basename(filepath).lower()
    if basename == "dockerfile":
        return "dockerfile"
    if basename == "makefile":
        return "makefile"
    return None
