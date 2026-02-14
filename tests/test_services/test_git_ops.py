"""Tests for strike/services/git_ops.py - GitOpsService.

Includes unit tests with mocked subprocess calls and integration tests
for git and gh CLI operations.
"""

from __future__ import annotations

import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from strike.services.git_ops import GitOpsService, GitOpsError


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

    def test_default_github_token(self):
        service = GitOpsService()
        assert service._github_token == ""

    def test_custom_github_token(self):
        service = GitOpsService(github_token="ghp_test_token")
        assert service._github_token == "ghp_test_token"


class TestGitOpsServiceRun:
    """Tests for the _run helper method."""

    @pytest.fixture
    def service(self):
        return GitOpsService()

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
        return GitOpsService()

    @pytest.mark.asyncio
    async def test_git_runs_git_command(self, service, tmp_path):
        with patch.object(service, "_run", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = "output"
            result = await service._git("status", cwd=str(tmp_path))

            mock_run.assert_called_once_with("git", "status", cwd=str(tmp_path))
            assert result == "output"


class TestGitOpsServiceGh:
    """Tests for the _gh helper method."""

    @pytest.fixture
    def service_with_token(self):
        return GitOpsService(github_token="ghp_test")

    @pytest.fixture
    def service_without_token(self):
        return GitOpsService()

    @pytest.mark.asyncio
    async def test_gh_sets_gh_token_env(self, service_with_token, tmp_path):
        with patch.object(
            service_with_token, "_run", new_callable=AsyncMock
        ) as mock_run:
            mock_run.return_value = "output"
            result = await service_with_token._gh("pr", "list", cwd=str(tmp_path))

            call_kwargs = mock_run.call_args[1]
            assert "env_extra" in call_kwargs
            assert call_kwargs["env_extra"]["GH_TOKEN"] == "ghp_test"

    @pytest.mark.asyncio
    async def test_gh_without_token(self, service_without_token, tmp_path):
        with patch.object(
            service_without_token, "_run", new_callable=AsyncMock
        ) as mock_run:
            mock_run.return_value = "output"
            result = await service_without_token._gh("pr", "list", cwd=str(tmp_path))

            call_kwargs = mock_run.call_args[1]
            assert call_kwargs.get("env_extra") == {}


class TestGitOpsServiceReadOperations:
    """Tests for read operations."""

    @pytest.fixture
    def service(self):
        return GitOpsService()

    @pytest.mark.asyncio
    async def test_get_branch_name(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = "feature/auth"

            result = await service.get_branch_name(str(tmp_path))

            mock_git.assert_called_once_with(
                "rev-parse", "--abbrev-ref", "HEAD", cwd=str(tmp_path)
            )
            assert result == "feature/auth"

    @pytest.mark.asyncio
    async def test_get_branch_name_main(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = "main"

            result = await service.get_branch_name(str(tmp_path))
            assert result == "main"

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
        return GitOpsService()

    @pytest.mark.asyncio
    async def test_stage_all(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = ""

            await service.stage_all(str(tmp_path))

            mock_git.assert_called_once_with("add", "-A", cwd=str(tmp_path))


class TestGitOpsServiceCommit:
    """Tests for commit operations."""

    @pytest.fixture
    def service(self):
        return GitOpsService()

    @pytest.mark.asyncio
    async def test_commit_changes(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.side_effect = ["", "abc123def456"]

            with patch.object(service, "stage_all", new_callable=AsyncMock):
                result = await service.commit_changes(
                    str(tmp_path), "feat: add feature"
                )

            assert result == "abc123def456"

    @pytest.mark.asyncio
    async def test_commit_changes_calls_stage_all(self, service, tmp_path):
        with patch.object(service, "stage_all", new_callable=AsyncMock) as mock_stage:
            with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
                mock_git.side_effect = ["", "abc123"]

                await service.commit_changes(str(tmp_path), "test commit")

                mock_stage.assert_called_once_with(str(tmp_path))


class TestGitOpsServicePush:
    """Tests for push operations."""

    @pytest.fixture
    def service(self):
        return GitOpsService()

    @pytest.mark.asyncio
    async def test_push_branch(self, service, tmp_path):
        with patch.object(
            service, "get_branch_name", new_callable=AsyncMock
        ) as mock_branch:
            with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
                mock_branch.return_value = "feature/auth"
                mock_git.return_value = ""

                await service.push_branch(str(tmp_path))

                mock_git.assert_called_once_with(
                    "push", "origin", "feature/auth", cwd=str(tmp_path)
                )

    @pytest.mark.asyncio
    async def test_push_branch_force(self, service, tmp_path):
        with patch.object(
            service, "get_branch_name", new_callable=AsyncMock
        ) as mock_branch:
            with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
                mock_branch.return_value = "feature/auth"
                mock_git.return_value = ""

                await service.push_branch(str(tmp_path), force=True)

                mock_git.assert_called_once()
                call_args = mock_git.call_args[0]
                assert "--force-with-lease" in call_args

    @pytest.mark.asyncio
    async def test_commit_and_push(self, service, tmp_path):
        with patch.object(
            service, "commit_changes", new_callable=AsyncMock
        ) as mock_commit:
            with patch.object(
                service, "push_branch", new_callable=AsyncMock
            ) as mock_push:
                mock_commit.return_value = "abc123"

                result = await service.commit_and_push(str(tmp_path), "test commit")

                mock_commit.assert_called_once()
                mock_push.assert_called_once()
                assert result == "abc123"


class TestGitOpsServicePR:
    """Tests for PR operations."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_token="ghp_test")

    @pytest.mark.asyncio
    async def test_create_pr(self, service, tmp_path):
        with patch.object(service, "_gh", new_callable=AsyncMock) as mock_gh:
            mock_gh.return_value = "https://github.com/org/repo/pull/142"

            result = await service.create_pr(
                str(tmp_path),
                title="feat: add feature",
                body="## Summary\nThis adds a feature",
                base="main",
            )

            assert result == "https://github.com/org/repo/pull/142"
            mock_gh.assert_called_once()
            call_args = mock_gh.call_args[0]
            assert "pr" in call_args
            assert "create" in call_args
            assert "--title" in call_args
            assert "feat: add feature" in call_args

    @pytest.mark.asyncio
    async def test_create_pr_draft(self, service, tmp_path):
        with patch.object(service, "_gh", new_callable=AsyncMock) as mock_gh:
            mock_gh.return_value = "https://github.com/org/repo/pull/142"

            result = await service.create_pr(
                str(tmp_path),
                title="WIP: feature",
                body="Work in progress",
                base="main",
                draft=True,
            )

            call_args = mock_gh.call_args[0]
            assert "--draft" in call_args

    @pytest.mark.asyncio
    async def test_create_pr_custom_base(self, service, tmp_path):
        with patch.object(service, "_gh", new_callable=AsyncMock) as mock_gh:
            mock_gh.return_value = "https://github.com/org/repo/pull/142"

            await service.create_pr(
                str(tmp_path),
                title="feat: feature",
                body="body",
                base="develop",
            )

            call_args = mock_gh.call_args[0]
            assert "develop" in call_args

    @pytest.mark.asyncio
    async def test_commit_push_pr(self, service, tmp_path):
        with patch.object(
            service, "commit_and_push", new_callable=AsyncMock
        ) as mock_cp:
            with patch.object(service, "create_pr", new_callable=AsyncMock) as mock_pr:
                mock_cp.return_value = "abc123"
                mock_pr.return_value = "https://github.com/org/repo/pull/142"

                result = await service.commit_push_pr(
                    str(tmp_path),
                    commit_message="feat: add feature",
                    pr_title="Add feature",
                    pr_body="This adds a feature",
                    base="main",
                )

                mock_cp.assert_called_once_with(str(tmp_path), "feat: add feature")
                mock_pr.assert_called_once()
                assert result == "https://github.com/org/repo/pull/142"


class TestGitOpsServiceErrorHandling:
    """Tests for error handling."""

    @pytest.fixture
    def service(self):
        return GitOpsService()

    @pytest.mark.asyncio
    async def test_git_error_propagates(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.side_effect = GitOpsError("git status", "not a repo", 128)

            with pytest.raises(GitOpsError):
                await service.get_branch_name(str(tmp_path))

    @pytest.mark.asyncio
    async def test_gh_error_propagates(self, service, tmp_path):
        service._github_token = "test"

        with patch.object(service, "_run", new_callable=AsyncMock) as mock_run:
            mock_run.side_effect = GitOpsError(
                "gh pr create", "authentication failed", 1
            )

            with pytest.raises(GitOpsError):
                await service.create_pr(str(tmp_path), title="t", body="b")


class TestGitOpsServiceIntegration:
    """Integration tests simulating real workflows."""

    @pytest.fixture
    def service(self):
        return GitOpsService(github_token="ghp_test")

    @pytest.mark.asyncio
    async def test_full_commit_push_pr_workflow(self, service, tmp_path):
        calls = []

        async def mock_git(*args, cwd):
            calls.append(("git", args, cwd))
            if "rev-parse" in args and "--abbrev-ref" in args:
                return "feature/new-feature"
            elif "rev-parse" in args and "HEAD" in args:
                return "abc123def456"
            return ""

        async def mock_gh(*args, cwd, env_extra=None):
            calls.append(("gh", args, cwd))
            return "https://github.com/org/repo/pull/142"

        service._git = mock_git
        service._gh = mock_gh

        pr_url = await service.commit_push_pr(
            str(tmp_path),
            commit_message="feat: implement new feature",
            pr_title="Implement new feature",
            pr_body="## Summary\nImplements the new feature\n\n## Test plan\n- [ ] Test manually",
            base="main",
        )

        assert pr_url == "https://github.com/org/repo/pull/142"

        git_calls = [c for c in calls if c[0] == "git"]
        gh_calls = [c for c in calls if c[0] == "gh"]

        assert len(git_calls) >= 4

        assert len(gh_calls) == 1

    @pytest.mark.asyncio
    async def test_multiple_commits_workflow(self, service, tmp_path):
        sha_counter = [0]

        async def mock_git(*args, cwd):
            if "rev-parse" in args and "HEAD" in args:
                sha_counter[0] += 1
                return f"commit{sha_counter[0]}abc123"
            elif "rev-parse" in args and "--abbrev-ref" in args:
                return "feature/multi-commit"
            return ""

        service._git = mock_git

        sha1 = await service.commit_changes(str(tmp_path), "first commit")
        sha2 = await service.commit_changes(str(tmp_path), "second commit")

        assert sha1 == "commit1abc123"
        assert sha2 == "commit2abc123"


class TestGitOpsServiceEdgeCases:
    """Edge case tests."""

    @pytest.fixture
    def service(self):
        return GitOpsService()

    @pytest.mark.asyncio
    async def test_empty_commit_message(self, service, tmp_path):
        with patch.object(service, "stage_all", new_callable=AsyncMock):
            with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
                mock_git.side_effect = ["", "abc123"]

                result = await service.commit_changes(str(tmp_path), "")

                commit_call = mock_git.call_args
                assert commit_call is not None

    @pytest.mark.asyncio
    async def test_multiline_commit_message(self, service, tmp_path):
        with patch.object(service, "stage_all", new_callable=AsyncMock):
            with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
                mock_git.side_effect = ["", "abc123"]

                multiline_msg = "feat: add feature\n\nThis is a detailed description\nspanning multiple lines"
                result = await service.commit_changes(str(tmp_path), multiline_msg)

                assert result == "abc123"

    @pytest.mark.asyncio
    async def test_special_characters_in_branch_name(self, service, tmp_path):
        with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
            mock_git.return_value = "feature/JIRA-123_fix-auth-bug"

            result = await service.get_branch_name(str(tmp_path))
            assert "JIRA-123" in result

    @pytest.mark.asyncio
    async def test_long_pr_body(self, service, tmp_path):
        service._github_token = "test"

        long_body = "x" * 50000

        with patch.object(service, "_gh", new_callable=AsyncMock) as mock_gh:
            mock_gh.return_value = "https://github.com/org/repo/pull/1"

            result = await service.create_pr(
                str(tmp_path),
                title="Large PR",
                body=long_body,
            )

            assert result is not None

    @pytest.mark.asyncio
    async def test_unicode_in_messages(self, service, tmp_path):
        with patch.object(service, "stage_all", new_callable=AsyncMock):
            with patch.object(service, "_git", new_callable=AsyncMock) as mock_git:
                mock_git.side_effect = ["", "abc123"]

                unicode_msg = "feat: 添加身份验证 🎉"
                result = await service.commit_changes(str(tmp_path), unicode_msg)

                assert result == "abc123"
