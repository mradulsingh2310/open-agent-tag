"""Tests for open-agent-tag/services/worktree.py - WorktreeManager.

Includes unit tests with mocked git commands and integration tests
for worktree lifecycle management.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.services.worktree import WorktreeManager


class TestWorktreeManagerInit:
    """Tests for WorktreeManager initialization."""

    def test_default_paths(self):
        manager = WorktreeManager()
        assert manager.BASE_REPOS == "/app/repos"
        assert manager.WORKTREE_ROOT == "/app/worktrees"

    def test_custom_paths(self):
        manager = WorktreeManager(
            base_repos="/custom/repos",
            worktree_root="/custom/worktrees",
        )
        assert manager.BASE_REPOS == "/custom/repos"
        assert manager.WORKTREE_ROOT == "/custom/worktrees"


class TestWorktreeManagerHelpers:
    """Tests for internal helper methods."""

    def test_base_repo_dir(self):
        manager = WorktreeManager(base_repos="/repos")
        assert manager._base_repo_dir("backend") == "/repos/backend"

    def test_worktree_path(self):
        manager = WorktreeManager(worktree_root="/worktrees")
        assert manager._worktree_path("task123", "backend") == "/worktrees/task123/backend"


class TestWorktreeManagerGit:
    """Tests for the _git helper method."""

    @pytest.fixture
    def manager(self, tmp_path):
        return WorktreeManager(
            base_repos=str(tmp_path / "repos"),
            worktree_root=str(tmp_path / "worktrees"),
        )

    @pytest.mark.asyncio
    async def test_git_success(self, manager, tmp_path):
        test_dir = tmp_path / "test_repo"
        test_dir.mkdir()

        rc, stdout, stderr = await manager._git("status", "--porcelain", cwd=str(test_dir))

        assert rc == 0 or rc == 128

    @pytest.mark.asyncio
    async def test_git_failure(self, manager, tmp_path):
        test_dir = tmp_path / "test_repo"
        test_dir.mkdir()

        rc, stdout, stderr = await manager._git("invalid-command", cwd=str(test_dir))

        assert rc != 0


class TestWorktreeManagerCreate:
    """Tests for create_worktree method."""

    @pytest.fixture
    def manager(self, tmp_path):
        return WorktreeManager(
            base_repos=str(tmp_path / "repos"),
            worktree_root=str(tmp_path / "worktrees"),
        )

    @pytest.fixture
    def mock_git(self):
        async def git_mock(*args, cwd):
            if "fetch" in args:
                return (0, "", "")
            if "worktree" in args and "add" in args:
                return (0, "", "")
            return (0, "", "")

        return git_mock

    @pytest.mark.asyncio
    async def test_create_worktree_auto_branch(self, manager, mock_git):
        manager._git = mock_git

        result = await manager.create_worktree(
            task_id="task_abc123",
            repo="backend",
        )

        assert "task_abc123" in result
        assert "backend" in result

    @pytest.mark.asyncio
    async def test_create_worktree_from_pr(self, manager, mock_git):
        manager._git = mock_git

        calls = []

        async def tracking_git(*args, cwd):
            calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        result = await manager.create_worktree(
            task_id="task_pr",
            repo="backend",
            from_pr=142,
        )

        fetch_call = next((c for c in calls if "fetch" in c), None)
        assert fetch_call is not None
        assert "pull/142/head:pr-142" in fetch_call

    @pytest.mark.asyncio
    async def test_create_worktree_existing_branch(self, manager, mock_git):
        manager._git = mock_git

        calls = []

        async def tracking_git(*args, cwd):
            calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        result = await manager.create_worktree(
            task_id="task_branch",
            repo="backend",
            branch="feature/auth",
        )

        fetch_call = next((c for c in calls if "fetch" in c), None)
        assert fetch_call is not None

    @pytest.mark.asyncio
    async def test_create_worktree_new_branch(self, manager, mock_git):
        manager._git = mock_git

        calls = []

        async def tracking_git(*args, cwd):
            calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        result = await manager.create_worktree(
            task_id="task_new",
            repo="backend",
            new_branch="feature/oauth",
        )

        worktree_call = next((c for c in calls if "worktree" in c), None)
        assert worktree_call is not None
        assert "-b" in worktree_call
        assert "feature/oauth" in worktree_call

    @pytest.mark.asyncio
    async def test_create_worktree_failure_raises(self, manager):
        async def failing_git(*args, cwd):
            return (1, "", "fatal: not a git repository")

        manager._git = failing_git

        with pytest.raises(RuntimeError, match="Failed to create worktree"):
            await manager.create_worktree(
                task_id="task_fail",
                repo="backend",
            )

    @pytest.mark.asyncio
    async def test_create_worktree_pr_failure(self, manager):
        async def failing_git(*args, cwd):
            if "worktree" in args:
                return (1, "", "error: worktree add failed")
            return (0, "", "")

        manager._git = failing_git

        with pytest.raises(RuntimeError, match="Failed to create worktree from PR"):
            await manager.create_worktree(
                task_id="task_pr_fail",
                repo="backend",
                from_pr=142,
            )

    @pytest.mark.asyncio
    async def test_create_worktree_branch_failure(self, manager):
        async def failing_git(*args, cwd):
            if "worktree" in args:
                return (1, "", "error: worktree add failed")
            return (0, "", "")

        manager._git = failing_git

        with pytest.raises(RuntimeError, match="Failed to create worktree for branch"):
            await manager.create_worktree(
                task_id="task_branch_fail",
                repo="backend",
                branch="feature/auth",
            )


class TestWorktreeManagerCleanup:
    """Tests for cleanup methods."""

    @pytest.fixture
    def manager(self, tmp_path):
        return WorktreeManager(
            base_repos=str(tmp_path / "repos"),
            worktree_root=str(tmp_path / "worktrees"),
        )

    @pytest.mark.asyncio
    async def test_cleanup_worktree(self, manager, tmp_path):
        task_dir = tmp_path / "worktrees" / "task_cleanup"
        repo_dir = task_dir / "backend"
        repo_dir.mkdir(parents=True)

        git_calls = []

        async def tracking_git(*args, cwd):
            git_calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        await manager.cleanup_worktree("task_cleanup", "backend")

        assert not repo_dir.exists()
        prune_call = next((c for c in git_calls if "prune" in c), None)
        assert prune_call is not None

    @pytest.mark.asyncio
    async def test_cleanup_worktree_nonexistent(self, manager, tmp_path):
        base_repo = tmp_path / "repos" / "backend"
        base_repo.mkdir(parents=True)

        git_calls = []

        async def tracking_git(*args, cwd):
            git_calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        await manager.cleanup_worktree("nonexistent", "backend")

    @pytest.mark.asyncio
    async def test_cleanup_task(self, manager, tmp_path):
        task_dir = tmp_path / "worktrees" / "task_multi"
        (task_dir / "backend").mkdir(parents=True)
        (task_dir / "admin").mkdir(parents=True)

        git_calls = []

        async def tracking_git(*args, cwd):
            git_calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        await manager.cleanup_task("task_multi")

        assert not task_dir.exists()

    @pytest.mark.asyncio
    async def test_cleanup_task_nonexistent(self, manager):
        await manager.cleanup_task("nonexistent_task")

    @pytest.mark.asyncio
    async def test_cleanup_stale(self, manager, tmp_path):
        worktree_root = tmp_path / "worktrees"
        worktree_root.mkdir()

        stale_dir = worktree_root / "stale_task"
        stale_dir.mkdir()

        fresh_dir = worktree_root / "fresh_task"
        fresh_dir.mkdir()

        stale_dir_stat = stale_dir.stat()
        old_time = time.time() - 7200
        os.utime(stale_dir, (old_time, old_time))

        git_calls = []

        async def tracking_git(*args, cwd):
            git_calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        await manager.cleanup_stale(ttl_seconds=3600)

        assert not stale_dir.exists()
        assert fresh_dir.exists()

    @pytest.mark.asyncio
    async def test_cleanup_stale_no_directory(self, manager):
        await manager.cleanup_stale(ttl_seconds=3600)


class TestWorktreeManagerList:
    """Tests for list_active method."""

    @pytest.fixture
    def manager(self, tmp_path):
        return WorktreeManager(
            base_repos=str(tmp_path / "repos"),
            worktree_root=str(tmp_path / "worktrees"),
        )

    @pytest.mark.asyncio
    async def test_list_active_empty(self, manager, tmp_path):
        worktree_root = tmp_path / "worktrees"
        worktree_root.mkdir()

        result = await manager.list_active()
        assert result == []

    @pytest.mark.asyncio
    async def test_list_active_with_worktrees(self, manager, tmp_path):
        worktree_root = tmp_path / "worktrees"

        task1_backend = worktree_root / "task1" / "backend"
        task1_backend.mkdir(parents=True)

        task1_admin = worktree_root / "task1" / "admin"
        task1_admin.mkdir(parents=True)

        task2_backend = worktree_root / "task2" / "backend"
        task2_backend.mkdir(parents=True)

        result = await manager.list_active()

        assert len(result) == 3

        task_ids = [r["task_id"] for r in result]
        repos = [r["repo"] for r in result]

        assert "task1" in task_ids
        assert "task2" in task_ids
        assert "backend" in repos
        assert "admin" in repos

    @pytest.mark.asyncio
    async def test_list_active_no_worktree_root(self, manager):
        result = await manager.list_active()
        assert result == []

    @pytest.mark.asyncio
    async def test_list_active_ignores_files(self, manager, tmp_path):
        worktree_root = tmp_path / "worktrees"
        worktree_root.mkdir()

        (worktree_root / "some_file.txt").write_text("test")

        result = await manager.list_active()
        assert result == []


class TestWorktreeManagerIntegration:
    """Integration tests for WorktreeManager."""

    @pytest.fixture
    def manager(self, tmp_path):
        return WorktreeManager(
            base_repos=str(tmp_path / "repos"),
            worktree_root=str(tmp_path / "worktrees"),
        )

    @pytest.mark.asyncio
    async def test_full_worktree_lifecycle(self, manager, tmp_path):
        worktree_root = tmp_path / "worktrees"
        base_repo = tmp_path / "repos" / "backend"
        base_repo.mkdir(parents=True)

        async def mock_git(*args, cwd):
            return (0, "", "")

        manager._git = mock_git

        wt_path = await manager.create_worktree(
            task_id="lifecycle_task",
            repo="backend",
            new_branch="feature/test",
        )

        os.makedirs(wt_path, exist_ok=True)

        assert os.path.exists(os.path.dirname(wt_path))

        active = await manager.list_active()
        assert len(active) == 1
        assert active[0]["task_id"] == "lifecycle_task"

        await manager.cleanup_worktree("lifecycle_task", "backend")

        active = await manager.list_active()
        assert len(active) == 0

    @pytest.mark.asyncio
    async def test_multiple_repos_same_task(self, manager, tmp_path):
        base_backend = tmp_path / "repos" / "backend"
        base_admin = tmp_path / "repos" / "admin"
        base_backend.mkdir(parents=True)
        base_admin.mkdir(parents=True)

        async def mock_git(*args, cwd):
            return (0, "", "")

        manager._git = mock_git

        path1 = await manager.create_worktree(
            task_id="multi_repo_task",
            repo="backend",
        )
        path2 = await manager.create_worktree(
            task_id="multi_repo_task",
            repo="admin",
        )

        os.makedirs(path1, exist_ok=True)
        os.makedirs(path2, exist_ok=True)

        active = await manager.list_active()
        assert len(active) == 2

        await manager.cleanup_task("multi_repo_task")

        active = await manager.list_active()
        assert len(active) == 0

    @pytest.mark.asyncio
    async def test_concurrent_cleanup(self, manager, tmp_path):
        worktree_root = tmp_path / "worktrees"

        for i in range(5):
            task_dir = worktree_root / f"task_{i}"
            (task_dir / "backend").mkdir(parents=True)

        async def mock_git(*args, cwd):
            return (0, "", "")

        manager._git = mock_git

        await asyncio.gather(*[manager.cleanup_task(f"task_{i}") for i in range(5)])

        for i in range(5):
            assert not (worktree_root / f"task_{i}").exists()


class TestWorktreeManagerEdgeCases:
    """Edge case tests."""

    @pytest.fixture
    def manager(self, tmp_path):
        return WorktreeManager(
            base_repos=str(tmp_path / "repos"),
            worktree_root=str(tmp_path / "worktrees"),
        )

    @pytest.mark.asyncio
    async def test_cleanup_worktree_with_stuck_directory(self, manager, tmp_path):
        task_dir = tmp_path / "worktrees" / "stuck_task"
        repo_dir = task_dir / "backend"
        repo_dir.mkdir(parents=True)

        async def failing_git(*args, cwd):
            return (1, "", "error")

        manager._git = failing_git

        await manager.cleanup_worktree("stuck_task", "backend")

        assert not repo_dir.exists()

    @pytest.mark.asyncio
    async def test_create_worktree_creates_parent_directory(self, manager, tmp_path):
        async def mock_git(*args, cwd):
            return (0, "", "")

        manager._git = mock_git

        result = await manager.create_worktree(
            task_id="new_task",
            repo="backend",
        )

        parent_dir = os.path.dirname(result)
        assert os.path.exists(parent_dir)

    @pytest.mark.asyncio
    async def test_auto_branch_name_truncation(self, manager, tmp_path):
        calls = []

        async def tracking_git(*args, cwd):
            calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        await manager.create_worktree(
            task_id="very_long_task_id_that_should_be_truncated",
            repo="backend",
        )

        worktree_call = next((c for c in calls if "worktree" in c), None)
        branch_arg_idx = worktree_call.index("-b") + 1
        branch_name = worktree_call[branch_arg_idx]
        assert branch_name.startswith("open-agent-tag/")
        assert len(branch_name) <= 32

    @pytest.mark.asyncio
    async def test_priority_from_pr_over_branch(self, manager, tmp_path):
        calls = []

        async def tracking_git(*args, cwd):
            calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        await manager.create_worktree(
            task_id="priority_task",
            repo="backend",
            branch="feature/auth",
            from_pr=142,
        )

        fetch_call = next((c for c in calls if "fetch" in c and "pull/142" in str(c)), None)
        assert fetch_call is not None

    @pytest.mark.asyncio
    async def test_priority_branch_over_new_branch(self, manager, tmp_path):
        calls = []

        async def tracking_git(*args, cwd):
            calls.append(args)
            return (0, "", "")

        manager._git = tracking_git

        await manager.create_worktree(
            task_id="priority_task2",
            repo="backend",
            branch="feature/auth",
            new_branch="feature/oauth",
        )

        worktree_call = next((c for c in calls if "worktree" in c and "add" in c), None)
        assert "feature/auth" in worktree_call
