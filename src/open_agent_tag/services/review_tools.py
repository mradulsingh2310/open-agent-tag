"""Review-specific operations: worktree management, diff trees, lint, CI status."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from open_agent_tag.common.config import RepoConfig, Settings
from open_agent_tag.services.diff_parser import (
    Hunk,
    HunkLine,
    hunk_to_dict,
    infer_language,
    is_binary,
    parse_unified_diff,
)
from open_agent_tag.services.worktree import WorktreeManager

log = logging.getLogger("open_agent_tag.review_tools")

MAX_LINT_OUTPUT_LINES = 200
LINT_TIMEOUT_SECONDS = 120
DIFF_TREE_MAX_FILES = 500


class ReviewToolsService:
    """Orchestrates review-specific operations on worktrees."""

    def __init__(
        self,
        worktree_manager: WorktreeManager,
        github_client: Any,
        config: Settings,
        session_factory: async_sessionmaker | None = None,
    ) -> None:
        self._wt = worktree_manager
        self._gh = github_client
        self._config = config
        self._session_factory = session_factory
        self._repo_configs: dict[str, RepoConfig] = {r.name: r for r in config.repos}

    # ------------------------------------------------------------------
    # Worktree lifecycle
    # ------------------------------------------------------------------

    async def create_review_worktree(self, repo: str, pr_number: int) -> str:
        """Create a worktree checked out to the PR branch. Returns the path."""
        task_id = f"review-{repo}-{pr_number}"
        path = await self._wt.create_worktree(
            task_id=task_id,
            repo=repo,
            from_pr=pr_number,
        )
        log.info("Review worktree created: %s", path)

        # Fetch main branch for diffing
        await self._wt._git("fetch", "origin", "main", cwd=path)

        # Materialize team review preferences into .claude/review/review.md
        await self._materialize_review_preferences(path, repo)

        return path

    async def _materialize_review_preferences(
        self, worktree_path: str, repo: str
    ) -> None:
        """Load review preferences from DB and write to worktree."""
        if not self._session_factory:
            log.debug("No session_factory — skipping review preferences materialization")
            return

        try:
            from open_agent_tag.db.repositories.review_preference_repo import (
                ReviewPreferenceRepository,
            )
            from open_agent_tag.services.review_preferences import materialize_review_md

            async with self._session_factory() as session:
                repo_prefs = ReviewPreferenceRepository(session)
                preferences = await repo_prefs.get_active_preferences(repo)

            if not preferences:
                log.debug("No review preferences for repo=%s", repo)
                return

            file_path = materialize_review_md(worktree_path, repo, preferences)
            log.info(
                "Materialized %d review preferences to %s",
                len(preferences),
                file_path,
            )
        except Exception:
            log.warning(
                "Failed to materialize review preferences for %s — continuing without them",
                repo,
                exc_info=True,
            )

    async def cleanup_review_worktree(self, repo: str, pr_number: int) -> str:
        """Remove the review worktree."""
        task_id = f"review-{repo}-{pr_number}"
        await self._wt.cleanup_worktree(task_id, repo)
        log.info("Review worktree cleaned up: task_id=%s repo=%s", task_id, repo)
        return "Worktree cleaned up."

    # ------------------------------------------------------------------
    # Diff tree
    # ------------------------------------------------------------------

    async def get_diff_tree(self, worktree_path: str) -> str:
        """Build a file-level diff summary from git diff main...HEAD.

        Returns JSON with file paths, status, language, and line counts.
        """
        # Get diff stat
        rc, stat_output, _ = await self._wt._git(
            "diff", "--stat", "origin/main...HEAD", cwd=worktree_path
        )

        # Get name-status for file-level info
        rc, name_status, _ = await self._wt._git(
            "diff", "--name-status", "origin/main...HEAD", cwd=worktree_path
        )

        # Get numstat for additions/deletions
        rc, numstat, _ = await self._wt._git(
            "diff", "--numstat", "origin/main...HEAD", cwd=worktree_path
        )

        files = []
        # Parse numstat: additions\tdeletions\tfilename
        for line in numstat.strip().split("\n"):
            if not line.strip():
                continue
            parts = line.split("\t", 2)
            if len(parts) < 3:
                continue
            adds_str, dels_str, filepath = parts
            # Binary files show "-" for adds/dels
            additions = int(adds_str) if adds_str != "-" else 0
            deletions = int(dels_str) if dels_str != "-" else 0
            language = infer_language(filepath)
            binary = is_binary(filepath)

            files.append({
                "path": filepath,
                "language": language,
                "additions": additions,
                "deletions": deletions,
                "binary": binary,
            })

        # Parse name-status for file status (A/M/D/R)
        status_map: dict[str, str] = {}
        for line in name_status.strip().split("\n"):
            if not line.strip():
                continue
            parts = line.split("\t", 1)
            if len(parts) >= 2:
                status_code = parts[0].strip()
                filepath = parts[-1].strip()
                status_map[filepath] = _status_label(status_code)

        for f in files:
            f["status"] = status_map.get(f["path"], "modified")

        # Truncate for very large PRs
        if len(files) > DIFF_TREE_MAX_FILES:
            files = files[:DIFF_TREE_MAX_FILES]
            log.warning(
                "Diff tree truncated to %d files (total exceeded limit)",
                DIFF_TREE_MAX_FILES,
            )

        total_additions = sum(f["additions"] for f in files)
        total_deletions = sum(f["deletions"] for f in files)

        tree = {
            "base": "origin/main",
            "total_files": len(files),
            "total_additions": total_additions,
            "total_deletions": total_deletions,
            "files": files,
        }

        return json.dumps(tree, indent=2)

    async def get_diff_tree_detail(
        self, worktree_path: str, file_path: str | None = None
    ) -> str:
        """Get hunk-level diff detail for specific file(s).

        If file_path is None, returns all files (can be large).
        """
        cmd = ["diff", "origin/main...HEAD"]
        if file_path:
            cmd.extend(["--", file_path])

        rc, diff_output, _ = await self._wt._git(*cmd, cwd=worktree_path)

        if not diff_output.strip():
            return json.dumps({"files": []})

        # Parse the unified diff into per-file hunks
        result_files = []
        current_file = None
        current_patch_lines: list[str] = []

        for line in diff_output.split("\n"):
            if line.startswith("diff --git"):
                # Flush previous file
                if current_file and current_patch_lines:
                    patch = "\n".join(current_patch_lines)
                    hunks = parse_unified_diff(patch)
                    result_files.append({
                        "path": current_file,
                        "hunks": [hunk_to_dict(h) for h in hunks],
                    })
                # Parse new file path
                parts = line.split(" b/", 1)
                current_file = parts[1] if len(parts) > 1 else None
                current_patch_lines = []
            elif current_file is not None:
                current_patch_lines.append(line)

        # Flush last file
        if current_file and current_patch_lines:
            patch = "\n".join(current_patch_lines)
            hunks = parse_unified_diff(patch)
            result_files.append({
                "path": current_file,
                "hunks": [hunk_to_dict(h) for h in hunks],
            })

        return json.dumps({"files": result_files}, indent=2)

    # ------------------------------------------------------------------
    # Lint
    # ------------------------------------------------------------------

    async def run_lint(
        self,
        repo: str,
        worktree_path: str,
        changed_files: list[str] | None = None,
    ) -> str:
        """Run configured lint commands for the repo. Returns combined output."""
        repo_config = self._repo_configs.get(repo)
        if not repo_config or not repo_config.review:
            return f"No review config found for repo '{repo}'."

        lint_commands = repo_config.review.lint_commands
        if not lint_commands:
            return f"No lint commands configured for repo '{repo}'."

        changed_str = " ".join(changed_files) if changed_files else ""

        results: list[str] = []
        for cmd_template in lint_commands:
            cmd = cmd_template.replace("{worktree_path}", worktree_path)
            cmd = cmd.replace("{changed_files}", changed_str)

            results.append(f"$ {cmd}")
            try:
                proc = await asyncio.create_subprocess_shell(
                    cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    cwd=worktree_path,
                )
                stdout, _ = await asyncio.wait_for(
                    proc.communicate(), timeout=LINT_TIMEOUT_SECONDS
                )
                output = stdout.decode(errors="replace")
                lines = output.strip().split("\n")
                if len(lines) > MAX_LINT_OUTPUT_LINES:
                    lines = lines[:MAX_LINT_OUTPUT_LINES]
                    lines.append(
                        f"... (truncated, {len(lines)} lines shown of more)"
                    )
                results.append("\n".join(lines))
                results.append(f"Exit code: {proc.returncode}")
            except asyncio.TimeoutError:
                results.append(f"TIMEOUT after {LINT_TIMEOUT_SECONDS}s")
            except Exception as e:
                results.append(f"ERROR: {e}")

            results.append("")

        return "\n".join(results)

    # ------------------------------------------------------------------
    # CI Status
    # ------------------------------------------------------------------

    async def get_pr_ci_status(self, repo: str, pr_number: int) -> str:
        """Fetch GitHub Actions check run results for the PR."""
        if not self._gh:
            return "GitHub client not available."

        return await self._gh.get_pr_check_runs(repo=repo, pr_number=pr_number)


def _status_label(code: str) -> str:
    """Convert git diff name-status code to human label."""
    return {
        "A": "added",
        "M": "modified",
        "D": "deleted",
        "R": "renamed",
        "C": "copied",
        "T": "type_changed",
    }.get(code[0] if code else "", "modified")
