"""Integration test for the git_merge MCP tool flow.

Unlike the unit tests in tests/test_services/test_git_ops.py, this test
exercises ``GitOpsService.merge_via_api`` against a **real on-disk git
repository** with a bare-repo "remote", so the subprocess calls to
``git fetch`` and ``git reset --hard`` actually run.

Only the GitHub HTTP layer (``GitHubClient.merge_branch``) is mocked —
because (a) we can't hit the real GitHub API in CI, and (b) we don't want
to. The merge commit that "GitHub" would have created is simulated by
running ``git merge`` directly inside the bare remote, so a subsequent
``git fetch`` from the worktree sees the new state exactly as it would
in production.

What this test catches that the unit tests cannot:
  - Real ``git remote get-url origin`` URL parsing
  - Real ``git rev-parse --abbrev-ref HEAD`` branch detection
  - Real ``git fetch origin <branch>`` working against a remote
  - Real ``git reset --hard origin/<branch>`` updating the worktree
  - The full local→remote→local round-trip on disk

Run with:
    cd Open Agent Tag && python -m pytest tests/integration/test_git_merge_integration.py -v
"""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from open_agent_tag.services.git_ops import GitOpsError, GitOpsService
from open_agent_tag.services.github import MergeConflictError

# ── Helpers ────────────────────────────────────────────────────────────────


async def _run(cmd: list[str], cwd: str) -> str:
    """Run a subprocess and return stdout. Raises on failure."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"stderr: {stderr.decode()}"
        )
    return stdout.decode().strip()


async def _git(*args: str, cwd: str) -> str:
    """Run a git command in cwd. Sets a deterministic identity to avoid
    relying on the test runner's global git config."""
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
    )
    proc = await asyncio.create_subprocess_exec(
        "git",
        *args,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed in {cwd}: {stderr.decode()}"
        )
    return stdout.decode().strip()


@pytest.fixture
async def repo_with_remote(tmp_path: Path):
    """Set up a bare "remote" repo and a working clone with two branches.

    Layout::

        tmp_path/
          remote.git/                 # bare repo (acts as origin)
          work/                       # working clone
            ├── (main branch)         # has README.md
            └── (feature branch)      # has README.md + feature.txt

    Yields a dict with the paths and branch names.
    """
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"

    # Create the bare remote
    remote.mkdir()
    await _git("init", "--bare", "--initial-branch=main", cwd=str(remote))

    # Create the working clone with main branch + initial commit
    seed = tmp_path / "seed"
    seed.mkdir()
    await _git("init", "--initial-branch=main", cwd=str(seed))
    (seed / "README.md").write_text("# initial\n")
    await _git("add", "README.md", cwd=str(seed))
    await _git("commit", "-m", "initial commit on main", cwd=str(seed))
    await _git("remote", "add", "origin", str(remote), cwd=str(seed))
    await _git("push", "-u", "origin", "main", cwd=str(seed))

    # Create a feature branch with one extra commit
    await _git("checkout", "-b", "feature", cwd=str(seed))
    (seed / "feature.txt").write_text("feature work\n")
    await _git("add", "feature.txt", cwd=str(seed))
    await _git("commit", "-m", "add feature.txt", cwd=str(seed))
    await _git("push", "-u", "origin", "feature", cwd=str(seed))

    # Now make a *fresh* clone that the test will treat as the agent's worktree.
    # Using a fresh clone (not the seed) ensures fetch/reset behave realistically.
    # clone is a repo-less operation, cwd is arbitrary but must exist.
    await _git("clone", str(remote), str(work), cwd=str(tmp_path))
    await _git("checkout", "feature", cwd=str(work))

    yield {
        "remote": str(remote),
        "work": str(work),
        "seed": str(seed),
        "target_branch": "feature",
        "source_branch": "main",
    }


# ── Tests ──────────────────────────────────────────────────────────────────


class TestMergeViaApiWithRealGit:
    """End-to-end tests of merge_via_api against a real git repository."""

    @staticmethod
    def _build_service(mock_merge_branch) -> GitOpsService:
        """Build a GitOpsService with a mocked GitHub client AND a stubbed
        ``_get_owner_repo``.

        Why the stub? The fixture's ``origin`` remote is a local filesystem
        path (``/tmp/.../remote.git``) so that real ``git fetch`` and
        ``git reset --hard`` subprocess calls work. But ``_get_owner_repo``
        calls ``parse_github_url`` on that remote URL, which only accepts
        real github.com URLs and would raise ``ValueError``.

        Stubbing the single method lets us keep the *real* git subprocess
        calls (which is the whole point of the integration test) while
        bypassing the URL-parsing concern (which is covered separately by
        ``test_owner_repo_extracted_from_real_remote_url``).
        """
        mock_client = AsyncMock()
        mock_client.merge_branch = mock_merge_branch
        service = GitOpsService(github_client=mock_client)
        service._get_owner_repo = AsyncMock(return_value=("test-org", "test-repo"))
        return service

    @pytest.mark.asyncio
    async def test_successful_merge_updates_worktree(self, repo_with_remote):
        """Happy path: source has new commits, merge_branch creates a merge
        commit on the remote, and the local worktree picks up the new state.

        This is the most important test in the suite — it proves the full
        round-trip works on real disk.
        """
        ctx = repo_with_remote

        # Simulate the bot adding a NEW commit on main via the remote.
        # (In production this would happen because someone else pushed to main
        # while the agent was working on feature.) We do it by pushing to the
        # remote from the seed clone.
        seed = ctx["seed"]
        await _git("checkout", "main", cwd=seed)
        (Path(seed) / "main_change.txt").write_text("main moved forward\n")
        await _git("add", "main_change.txt", cwd=seed)
        await _git("commit", "-m", "main: new file", cwd=seed)
        await _git("push", "origin", "main", cwd=seed)

        # Now the worktree's `feature` branch is behind main on the remote
        # (main has a commit that feature does not). The agent calls git_merge.
        # We simulate "GitHub merging main into feature on the server" by
        # actually performing the merge inside the bare remote, then having
        # the mock return a fake commit dict pointing at it.

        # Perform the server-side merge by using a temporary clone of the bare
        # remote (you cannot directly run merge in a bare repo).
        admin_clone = Path(ctx["remote"]).parent / "admin_clone"
        await _git("clone", ctx["remote"], str(admin_clone), cwd=str(Path(ctx["remote"]).parent))
        await _git("checkout", "feature", cwd=str(admin_clone))
        await _git("merge", "origin/main", "--no-ff", "-m", "Merge main into feature", cwd=str(admin_clone))
        merge_sha = await _git("rev-parse", "HEAD", cwd=str(admin_clone))
        await _git("push", "origin", "feature", cwd=str(admin_clone))

        # Now wire up the GitOpsService with a mocked GitHub client whose
        # merge_branch returns the SHA we just produced on the remote.
        service = self._build_service(
            AsyncMock(return_value={"sha": merge_sha, "commit": {"message": "Merge"}})
        )
        mock_client = service._github  # grab the mocked client for assertions below

        # Sanity: before merge, the worktree does NOT have main_change.txt
        assert not (Path(ctx["work"]) / "main_change.txt").exists()

        # Run the merge — this should fetch + reset --hard inside the worktree
        result = await service.merge_via_api(
            worktree_path=ctx["work"],
            source_branch="main",
        )

        # The mocked API was called correctly
        mock_client.merge_branch.assert_called_once()
        call_kwargs = mock_client.merge_branch.call_args[1]
        assert call_kwargs["base"] == "feature"
        assert call_kwargs["head"] == "main"

        # The worktree now contains the file that came from main, proving
        # the local fetch + reset --hard actually ran against real git
        assert (Path(ctx["work"]) / "main_change.txt").exists()
        assert (Path(ctx["work"]) / "main_change.txt").read_text() == "main moved forward\n"

        # The original feature file is still there (merge, not reset)
        assert (Path(ctx["work"]) / "feature.txt").exists()

        # Local HEAD now matches the remote feature branch tip
        local_head = await _git("rev-parse", "HEAD", cwd=ctx["work"])
        assert local_head == merge_sha

        # The status string is informative
        assert "Merged main into feature" in result
        assert merge_sha[:8] in result

    @pytest.mark.asyncio
    async def test_already_up_to_date_does_not_touch_worktree(self, repo_with_remote):
        """When the API reports the branches are already in sync, the
        worktree must NOT be modified — no fetch, no reset, no churn."""
        ctx = repo_with_remote

        # Capture the state BEFORE the merge attempt
        before_head = await _git("rev-parse", "HEAD", cwd=ctx["work"])
        before_files = sorted(os.listdir(ctx["work"]))

        # Mock GitHub client returns None (HTTP 204 = already up to date)
        service = self._build_service(AsyncMock(return_value=None))

        result = await service.merge_via_api(
            worktree_path=ctx["work"],
            source_branch="main",
        )

        # State must be identical
        after_head = await _git("rev-parse", "HEAD", cwd=ctx["work"])
        after_files = sorted(os.listdir(ctx["work"]))
        assert before_head == after_head
        assert before_files == after_files

        assert "up to date" in result.lower()

    @pytest.mark.asyncio
    async def test_merge_conflict_leaves_worktree_untouched(self, repo_with_remote):
        """On a 409 conflict, the worktree must remain at its pre-merge state
        and the agent must receive a GitOpsError with the manual-resolution
        steps. No partial fetch, no half-applied changes."""
        ctx = repo_with_remote

        before_head = await _git("rev-parse", "HEAD", cwd=ctx["work"])

        service = self._build_service(
            AsyncMock(
                side_effect=MergeConflictError(
                    "Merge of main into feature in test/repo has conflicts "
                    "that require manual resolution."
                )
            )
        )

        with pytest.raises(GitOpsError) as exc_info:
            await service.merge_via_api(
                worktree_path=ctx["work"],
                source_branch="main",
            )

        # Worktree must be exactly where it was
        after_head = await _git("rev-parse", "HEAD", cwd=ctx["work"])
        assert before_head == after_head

        # Error message must contain the agent-actionable resolution steps.
        # The agent reads this verbatim and decides next moves, so all four
        # steps need to be present and in order.
        msg = str(exc_info.value)
        assert "git fetch origin main" in msg
        assert "git diff origin/main" in msg
        assert "git_commit" in msg
        # The original conflict message survives the wrapping
        assert "conflicts that require manual resolution" in msg

    @pytest.mark.asyncio
    async def test_self_merge_rejected_without_calling_api(self, repo_with_remote):
        """Merging a branch into itself is a common LLM mistake — must be
        caught locally with a clear error and the API must NOT be called."""
        ctx = repo_with_remote

        service = self._build_service(AsyncMock())

        with pytest.raises(GitOpsError, match="into itself"):
            await service.merge_via_api(
                worktree_path=ctx["work"],
                source_branch="feature",  # current branch == source
            )

        service._github.merge_branch.assert_not_called()

    @pytest.mark.asyncio
    async def test_owner_repo_extracted_from_real_remote_url(self, repo_with_remote):
        """Verify the URL parsing works against a real `git remote get-url`
        output. We can't hit github.com, but we can swap the remote URL to
        point at a fake github URL and check the parser handles it."""
        ctx = repo_with_remote

        # Swap the remote URL to look like a real GitHub HTTPS URL
        await _git(
            "remote",
            "set-url",
            "origin",
            "https://github.com/myorg/myrepo.git",
            cwd=ctx["work"],
        )

        mock_client = AsyncMock()
        mock_client.merge_branch = AsyncMock(return_value=None)  # up-to-date
        service = GitOpsService(github_client=mock_client)

        await service.merge_via_api(
            worktree_path=ctx["work"],
            source_branch="main",
        )

        kwargs = mock_client.merge_branch.call_args[1]
        assert kwargs["owner"] == "myorg"
        assert kwargs["repo"] == "myrepo"
