"""Tests for open-agent-tag/services/git_ops.py - GitOpsService.

Tests for API-based commit and PR operations.
"""

from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.services.git_ops import GitOpsError, GitOpsService
from open_agent_tag.services.github import MergeConflictError
from open_agent_tag.services.github.git_api import FileChange


class TestGitOpsError:
    """Tests for GitOpsError exception."""

    def test_basic_creation(self):
        error = GitOpsError("git status", "fatal: not a git repo", 128)
        assert error.command == "git status"
        assert error.stderr == "fatal: not a git repo"
        assert error.returncode == 128

    def test_str_representation(self):
        error = GitOpsError("git status", "fatal: not a git repo", 128)
        assert "git status" in str(error)
        assert "128" in str(error)
        assert "fatal: not a git repo" in str(error)

    def test_inherits_from_exception(self):
        error = GitOpsError("cmd", "error", 1)
        assert isinstance(error, Exception)


class TestGitOpsServiceInit:
    """Tests for GitOpsService initialization."""

    def test_requires_github_client(self):
        mock_client = MagicMock()
        service = GitOpsService(github_client=mock_client)
        assert service._github is mock_client


class TestGitOpsServiceRun:
    """Tests for the _run helper method."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_client=MagicMock())

    @pytest.mark.asyncio
    async def test_run_success(self, service, tmp_path):
        result = await service._run("echo", "hello", cwd=str(tmp_path))
        assert result.strip() == "hello"

    @pytest.mark.asyncio
    async def test_run_failure_raises_git_ops_error(self, service, tmp_path):
        with pytest.raises(GitOpsError) as exc_info:
            await service._run("false", cwd=str(tmp_path))
        assert exc_info.value.returncode != 0

    @pytest.mark.asyncio
    async def test_run_with_env_extra(self, service, tmp_path):
        env_extra = {"MY_VAR": "test_value"}
        result = await service._run(
            "sh", "-c", "echo $MY_VAR", cwd=str(tmp_path), env_extra=env_extra
        )
        assert result.strip() == "test_value"


class TestGitOpsServiceGit:
    """Tests for the _git helper method."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_client=MagicMock())

    @pytest.mark.asyncio
    async def test_git_runs_git_command(self, service, tmp_path):
        with patch.object(service, "_run", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = "output"
            result = await service._git("status", cwd=str(tmp_path))

            mock_run.assert_called_once_with("git", "status", cwd=str(tmp_path))
            assert result == "output"


class TestGitOpsServiceReadOperations:
    """Tests for read operations."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_client=MagicMock())

    @pytest.mark.asyncio
    async def test_get_branch_name(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = "feature/auth"
            result = await service.get_branch_name(str(tmp_path))
            mock_git.assert_called_once_with("rev-parse", "--abbrev-ref", "HEAD", cwd=str(tmp_path))
            assert result == "feature/auth"

    @pytest.mark.asyncio
    async def test_get_status_clean(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = ""
            result = await service.get_status(str(tmp_path))
            mock_git.assert_called_once_with("status", "--porcelain", cwd=str(tmp_path))
            assert result == ""

    @pytest.mark.asyncio
    async def test_get_status_dirty(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = "M file1.py\nA file2.py\n?? file3.py"
            result = await service.get_status(str(tmp_path))
            assert "M file1.py" in result

    @pytest.mark.asyncio
    async def test_get_current_sha(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = "abc123def456789"
            result = await service.get_current_sha(str(tmp_path))
            mock_git.assert_called_once_with("rev-parse", "HEAD", cwd=str(tmp_path))
            assert result == "abc123def456789"


class TestGitOpsServiceStageAll:
    """Tests for stage_all operation."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_client=MagicMock())

    @pytest.mark.asyncio
    async def test_stage_all(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = ""
            await service.stage_all(str(tmp_path))
            mock_git.assert_called_once_with("add", "-A", cwd=str(tmp_path))


class TestGetOwnerRepo:
    """Tests for _get_owner_repo."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_client=MagicMock())

    @pytest.mark.asyncio
    async def test_extracts_owner_repo_from_https(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = "https://github.com/myorg/myrepo.git"
            owner, repo = await service._get_owner_repo(str(tmp_path))
            assert owner == "myorg"
            assert repo == "myrepo"

    @pytest.mark.asyncio
    async def test_strips_token_from_url(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = "https://x-access-token:ghs_abc123@github.com/myorg/myrepo.git"
            owner, repo = await service._get_owner_repo(str(tmp_path))
            assert owner == "myorg"
            assert repo == "myrepo"


class TestCollectChanges:
    """Tests for _collect_changes."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_client=MagicMock())

    @pytest.mark.asyncio
    async def test_empty_worktree_returns_empty(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            # stage_all returns nothing, porcelain returns empty
            mock_git.side_effect = ["", ""]
            changes = await service._collect_changes(str(tmp_path))
            assert changes == []

    @pytest.mark.asyncio
    async def test_modified_file(self, service, tmp_path):
        # Create a file in tmp_path
        test_file = tmp_path / "hello.py"
        test_file.write_text("print('hello')\n")

        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.side_effect = [
                "",  # stage_all
                "M  hello.py",  # status --porcelain
                "100644 abc123 0\thello.py",  # ls-files -s
            ]
            changes = await service._collect_changes(str(tmp_path))
            assert len(changes) == 1
            assert changes[0].path == "hello.py"
            assert changes[0].content == "print('hello')\n"
            assert changes[0].mode == "100644"

    @pytest.mark.asyncio
    async def test_deleted_file(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.side_effect = [
                "",  # stage_all
                "D  removed.py",  # status --porcelain
            ]
            changes = await service._collect_changes(str(tmp_path))
            assert len(changes) == 1
            assert changes[0].path == "removed.py"
            assert changes[0].content is None

    @pytest.mark.asyncio
    async def test_renamed_file(self, service, tmp_path):
        new_file = tmp_path / "new_name.py"
        new_file.write_text("content\n")

        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.side_effect = [
                "",  # stage_all
                "R  old_name.py -> new_name.py",  # status --porcelain
                "100644 abc123 0\tnew_name.py",  # ls-files -s
            ]
            changes = await service._collect_changes(str(tmp_path))
            # Should produce a delete of old + add of new
            assert len(changes) == 2
            assert changes[0].path == "old_name.py"
            assert changes[0].content is None
            assert changes[1].path == "new_name.py"
            assert changes[1].content == "content\n"

    @pytest.mark.asyncio
    async def test_executable_file(self, service, tmp_path):
        script = tmp_path / "run.sh"
        script.write_text("#!/bin/bash\necho hi\n")

        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.side_effect = [
                "",  # stage_all
                "A  run.sh",  # status --porcelain
                "100755 abc123 0\trun.sh",  # ls-files -s
            ]
            changes = await service._collect_changes(str(tmp_path))
            assert len(changes) == 1
            assert changes[0].mode == "100755"


class TestCommitViaApi:
    """Tests for commit_via_api."""

    @pytest.fixture
    def mock_client(self):
        client = AsyncMock()
        client.commit_files_via_api = AsyncMock(return_value="abc123def456")
        return client

    @pytest.fixture
    def service(self, mock_client):
        return GitOpsService(github_client=mock_client)

    @pytest.mark.asyncio
    async def test_commit_via_api_success(self, service, mock_client, tmp_path):
        changes = [FileChange(path="file.py", content="hello")]

        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock) as mock_or:
            with patch.object(service, "get_branch_name", new_callable=AsyncMock) as mock_branch:
                with patch.object(service, "get_current_sha", new_callable=AsyncMock) as mock_sha:
                    with patch.object(service, "_collect_changes", new_callable=AsyncMock) as mock_changes:
                        with patch.object(service, "_git", new_callable=AsyncMock):
                            mock_or.return_value = ("myorg", "myrepo")
                            mock_branch.return_value = "feature/test"
                            mock_sha.return_value = "parent_sha_123"
                            mock_changes.return_value = changes

                            result = await service.commit_via_api(str(tmp_path), "test commit")

        assert result == "abc123def456"
        mock_client.commit_files_via_api.assert_called_once_with(
            owner="myorg",
            repo="myrepo",
            branch="feature/test",
            message="test commit",
            changes=changes,
            parent_sha="parent_sha_123",
        )

    @pytest.mark.asyncio
    async def test_commit_via_api_no_changes(self, service, tmp_path):
        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock) as mock_or:
            with patch.object(service, "get_branch_name", new_callable=AsyncMock) as mock_branch:
                with patch.object(service, "get_current_sha", new_callable=AsyncMock) as mock_sha:
                    with patch.object(service, "_collect_changes", new_callable=AsyncMock) as mock_changes:
                        mock_or.return_value = ("myorg", "myrepo")
                        mock_branch.return_value = "main"
                        mock_sha.return_value = "sha123"
                        mock_changes.return_value = []

                        with pytest.raises(GitOpsError, match="nothing to commit"):
                            await service.commit_via_api(str(tmp_path), "empty commit")

    @pytest.mark.asyncio
    async def test_commit_via_api_syncs_worktree(self, service, mock_client, tmp_path):
        """After API commit, local worktree should be synced via fetch+reset."""
        changes = [FileChange(path="f.py", content="x")]
        git_calls = []

        async def track_git(*args, cwd):
            git_calls.append(args)
            return ""

        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock, return_value=("o", "r")):
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="feat"):
                with patch.object(service, "get_current_sha", new_callable=AsyncMock, return_value="sha"):
                    with patch.object(service, "_collect_changes", new_callable=AsyncMock, return_value=changes):
                        with patch.object(service, "_git", side_effect=track_git):
                            await service.commit_via_api(str(tmp_path), "msg")

        # Should have fetch + reset calls
        assert ("fetch", "origin", "feat") in git_calls
        assert ("reset", "--hard", "origin/feat") in git_calls


class TestCreatePrViaApi:
    """Tests for create_pr_via_api."""

    @pytest.fixture
    def mock_client(self):
        client = AsyncMock()
        client.create_pull_request = AsyncMock(
            return_value={"html_url": "https://github.com/org/repo/pull/42"}
        )
        return client

    @pytest.fixture
    def service(self, mock_client):
        return GitOpsService(github_client=mock_client)

    @pytest.mark.asyncio
    async def test_create_pr_via_api(self, service, mock_client, tmp_path):
        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock, return_value=("org", "repo")):
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="feature/x"):
                result = await service.create_pr_via_api(
                    str(tmp_path), title="My PR", body="Description"
                )

        assert result == "https://github.com/org/repo/pull/42"
        mock_client.create_pull_request.assert_called_once_with(
            owner="org",
            repo="repo",
            title="My PR",
            body="Description",
            head="feature/x",
            base="main",
            draft=False,
        )

    @pytest.mark.asyncio
    async def test_create_pr_draft(self, service, mock_client, tmp_path):
        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock, return_value=("org", "repo")):
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="feat"):
                await service.create_pr_via_api(
                    str(tmp_path), title="WIP", body="wip", base="develop", draft=True
                )

        call_kwargs = mock_client.create_pull_request.call_args[1]
        assert call_kwargs["base"] == "develop"
        assert call_kwargs["draft"] is True


class TestPull:
    """Tests for pull."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_client=MagicMock())

    @pytest.mark.asyncio
    async def test_pull(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="main"):
                mock_git.side_effect = ["", "Already up to date."]
                result = await service.pull(str(tmp_path))
                assert "up to date" in result.lower() or result == "Already up to date."


class TestMergeViaApi:
    """Tests for merge_via_api — the high-level orchestrator that wraps
    merge_branch and re-syncs the local worktree.

    These tests mock the GitHubClient at the merge_branch boundary and
    use patch.object for the worktree-side helpers, matching the style
    used by TestCommitViaApi above. The integration test in
    tests/integration/test_git_merge_integration.py exercises the same
    flow with a real on-disk git repo.
    """

    @pytest.fixture
    def mock_client(self):
        client = AsyncMock()
        client.merge_branch = AsyncMock(
            return_value={"sha": "merge_commit_sha_abcdef12", "commit": {}}
        )
        return client

    @pytest.fixture
    def service(self, mock_client):
        return GitOpsService(github_client=mock_client)

    @pytest.mark.asyncio
    async def test_merge_success_returns_status_string(self, service, mock_client, tmp_path):
        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock, return_value=("o", "r")):
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="feature"):
                with patch.object(service, "_git", new_callable=AsyncMock):
                    result = await service.merge_via_api(
                        worktree_path=str(tmp_path),
                        source_branch="main",
                    )

        # API was called with the worktree branch as base, source as head
        mock_client.merge_branch.assert_called_once_with(
            owner="o",
            repo="r",
            base="feature",
            head="main",
            commit_message=None,
        )
        # Status string should mention what happened, the merge SHA prefix, and "synced"
        assert "Merged main into feature" in result
        assert "merge_co" in result  # first 8 chars of the sha
        assert "synced" in result.lower()

    @pytest.mark.asyncio
    async def test_merge_passes_custom_commit_message(self, service, mock_client, tmp_path):
        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock, return_value=("o", "r")):
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="feat"):
                with patch.object(service, "_git", new_callable=AsyncMock):
                    await service.merge_via_api(
                        worktree_path=str(tmp_path),
                        source_branch="main",
                        commit_message="Pull main into feat",
                    )

        kwargs = mock_client.merge_branch.call_args[1]
        assert kwargs["commit_message"] == "Pull main into feat"

    @pytest.mark.asyncio
    async def test_merge_already_up_to_date_skips_sync(self, service, mock_client, tmp_path):
        """When merge_branch returns None (HTTP 204), there's nothing on the
        remote to sync TO. The fetch+reset must NOT run — otherwise we'd
        waste a network round-trip on every up-to-date check."""
        mock_client.merge_branch = AsyncMock(return_value=None)

        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock, return_value=("o", "r")):
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="feat"):
                with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
                    result = await service.merge_via_api(
                        worktree_path=str(tmp_path),
                        source_branch="main",
                    )

        assert "up to date" in result.lower()
        # No git calls — neither fetch nor reset should run
        mock_git.assert_not_called()

    @pytest.mark.asyncio
    async def test_merge_syncs_worktree_after_success(self, service, mock_client, tmp_path):
        """After a successful merge, fetch + reset --hard must run against
        the worktree branch (NOT the source branch) to bring the local
        worktree to the new merged state on the remote."""
        git_calls = []

        async def track_git(*args, cwd):
            git_calls.append(args)
            return ""

        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock, return_value=("o", "r")):
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="feature"):
                with patch.object(service, "_git", side_effect=track_git):
                    await service.merge_via_api(
                        worktree_path=str(tmp_path),
                        source_branch="main",
                    )

        # Must fetch the WORKTREE branch (which now has the new merge commit
        # on the remote), not the source branch.
        assert ("fetch", "origin", "feature") in git_calls
        assert ("reset", "--hard", "origin/feature") in git_calls
        # Crucial: must NOT fetch origin/main, that's not where the merge landed
        assert ("fetch", "origin", "main") not in git_calls

    @pytest.mark.asyncio
    async def test_merge_conflict_raises_with_resolution_steps(self, service, mock_client, tmp_path):
        """A 409 conflict from the API must surface as a GitOpsError whose
        message contains the exact step-by-step manual resolution path the
        agent should follow. The agent reads this error message verbatim
        and decides what to do next, so the steps need to be present."""
        mock_client.merge_branch = AsyncMock(
            side_effect=MergeConflictError(
                "Merge of main into feature in o/r has conflicts that require manual resolution."
            )
        )

        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock, return_value=("o", "r")):
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="feature"):
                with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
                    with pytest.raises(GitOpsError) as exc_info:
                        await service.merge_via_api(
                            worktree_path=str(tmp_path),
                            source_branch="main",
                        )

        # Sync must NOT run on conflict — the worktree hasn't moved
        mock_git.assert_not_called()

        msg = str(exc_info.value)
        # Original conflict message preserved
        assert "conflicts that require manual resolution" in msg
        # All four resolution steps must be present (the agent depends on these)
        assert "git fetch origin main" in msg
        assert "git diff origin/main" in msg
        assert "Edit" in msg or "edit" in msg.lower()
        assert "git_commit" in msg

    @pytest.mark.asyncio
    async def test_merge_self_into_self_rejected(self, service, mock_client, tmp_path):
        """Common LLM mistake: confusing 'merge from main' with 'merge to
        main' and trying to merge a branch into itself. Catch it locally
        with a clear error rather than letting GitHub return a confusing
        422 from the merges endpoint."""
        with patch.object(service, "_get_owner_repo", new_callable=AsyncMock, return_value=("o", "r")):
            with patch.object(service, "get_branch_name", new_callable=AsyncMock, return_value="feature"):
                with pytest.raises(GitOpsError, match="into itself"):
                    await service.merge_via_api(
                        worktree_path=str(tmp_path),
                        source_branch="feature",  # same as current branch
                    )

        # GitHub API must never be called for self-merge
        mock_client.merge_branch.assert_not_called()


class TestGitOpsServiceErrorHandling:
    """Tests for error handling."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_client=MagicMock())

    @pytest.mark.asyncio
    async def test_git_error_propagates(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.side_effect = GitOpsError("git status", "not a repo", 128)
            with pytest.raises(GitOpsError):
                await service.get_branch_name(str(tmp_path))
