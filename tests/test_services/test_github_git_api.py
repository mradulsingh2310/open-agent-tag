"""Tests for open-agent-tag/services/github/git_api.py - GitHubGitAPIMixin."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from open_agent_tag.services.github.git_api import (
    FileChange,
    GitHubGitAPIMixin,
    MergeConflictError,
)

# Canonical bot identity used by every test in this file. Matches the format
# the real GitHubAppAuth would produce: "<bot_user_id>+<slug>[bot]@users.noreply…"
_BOT_USERNAME = "open-agent-tag-bot[bot]"
_BOT_EMAIL = "12345678+open-agent-tag-bot[bot]@users.noreply.github.com"


class MockGitAPIMixin(GitHubGitAPIMixin):
    """Test harness that provides mock _api_* methods.

    Also stubs out the ``_auth`` attribute that ``create_commit`` reads to
    inject author/committer fields. The mock identity matches the canonical
    GitHub App noreply email format.
    """

    def __init__(self):
        self._api_post = AsyncMock()
        self._api_patch = AsyncMock()
        self._api_get = AsyncMock()
        self._format_error = MagicMock(return_value="error message")

        self._auth = MagicMock()
        self._auth.get_bot_username = AsyncMock(return_value=_BOT_USERNAME)
        self._auth.get_bot_email = AsyncMock(return_value=_BOT_EMAIL)


class TestCreateBlob:

    @pytest.mark.asyncio
    async def test_create_blob_text(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"sha": "blob_sha_123"}, {})

        sha = await mixin.create_blob("owner", "repo", "hello world")
        assert sha == "blob_sha_123"
        mixin._api_post.assert_called_once_with(
            "/repos/owner/repo/git/blobs",
            json_body={"content": "hello world", "encoding": "utf-8"},
        )

    @pytest.mark.asyncio
    async def test_create_blob_base64(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"sha": "blob_sha_456"}, {})

        sha = await mixin.create_blob("owner", "repo", "base64data", encoding="base64")
        assert sha == "blob_sha_456"

    @pytest.mark.asyncio
    async def test_create_blob_failure(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (422, "Unprocessable", {})

        with pytest.raises(RuntimeError, match="Failed to create blob"):
            await mixin.create_blob("owner", "repo", "content")


class TestCreateTree:

    @pytest.mark.asyncio
    async def test_create_tree(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"sha": "tree_sha_789"}, {})

        tree_items = [
            {"path": "file.py", "mode": "100644", "type": "blob", "sha": "blob_sha"}
        ]
        sha = await mixin.create_tree("owner", "repo", "base_tree_sha", tree_items)
        assert sha == "tree_sha_789"

    @pytest.mark.asyncio
    async def test_create_tree_with_deletion(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"sha": "tree_sha"}, {})

        tree_items = [
            {"path": "deleted.py", "mode": "100644", "type": "blob", "sha": None}
        ]
        await mixin.create_tree("owner", "repo", "base", tree_items)
        call_body = mixin._api_post.call_args[1]["json_body"]
        assert call_body["tree"][0]["sha"] is None


class TestCreateCommit:

    @pytest.mark.asyncio
    async def test_create_commit(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"sha": "commit_sha_abc"}, {})

        sha = await mixin.create_commit(
            "owner", "repo", "feat: add feature", "tree_sha", ["parent_sha"]
        )
        assert sha == "commit_sha_abc"
        call_body = mixin._api_post.call_args[1]["json_body"]
        assert call_body["message"] == "feat: add feature"
        assert call_body["tree"] == "tree_sha"
        assert call_body["parents"] == ["parent_sha"]

    @pytest.mark.asyncio
    async def test_create_commit_injects_bot_identity(self):
        """Author and committer must be set explicitly to the bot identity.

        This is the regression test for the bot-attribution bug — if these
        fields ever stop being injected, commits could leak under the wrong
        identity even on the API path.
        """
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"sha": "sha"}, {})

        await mixin.create_commit(
            "owner", "repo", "msg", "tree_sha", ["parent_sha"]
        )

        body = mixin._api_post.call_args[1]["json_body"]
        assert body["author"] == {"name": _BOT_USERNAME, "email": _BOT_EMAIL}
        assert body["committer"] == {"name": _BOT_USERNAME, "email": _BOT_EMAIL}
        # Sanity-check that the bot identity actually came from the auth mock
        mixin._auth.get_bot_username.assert_awaited_once()
        mixin._auth.get_bot_email.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_create_commit_failure_raises(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (422, "Unprocessable", {})

        with pytest.raises(RuntimeError, match="Failed to create commit"):
            await mixin.create_commit(
                "owner", "repo", "msg", "tree_sha", ["parent_sha"]
            )


class TestUpdateRef:

    @pytest.mark.asyncio
    async def test_update_ref(self):
        mixin = MockGitAPIMixin()
        mixin._api_patch.return_value = (200, {"ref": "refs/heads/main"}, {})

        await mixin.update_ref("owner", "repo", "heads/main", "new_sha")
        mixin._api_patch.assert_called_once_with(
            "/repos/owner/repo/git/refs/heads/main",
            json_body={"sha": "new_sha", "force": False},
        )

    @pytest.mark.asyncio
    async def test_update_ref_force(self):
        mixin = MockGitAPIMixin()
        mixin._api_patch.return_value = (200, {}, {})

        await mixin.update_ref("owner", "repo", "heads/feat", "sha", force=True)
        call_body = mixin._api_patch.call_args[1]["json_body"]
        assert call_body["force"] is True

    @pytest.mark.asyncio
    async def test_update_ref_failure(self):
        mixin = MockGitAPIMixin()
        mixin._api_patch.return_value = (422, "error", {})

        with pytest.raises(RuntimeError, match="Failed to update ref"):
            await mixin.update_ref("owner", "repo", "heads/main", "sha")


class TestCreateRef:

    @pytest.mark.asyncio
    async def test_create_ref(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"ref": "refs/heads/new-branch"}, {})

        await mixin.create_ref("owner", "repo", "refs/heads/new-branch", "sha")
        mixin._api_post.assert_called_once_with(
            "/repos/owner/repo/git/refs",
            json_body={"ref": "refs/heads/new-branch", "sha": "sha"},
        )


class TestGetRef:

    @pytest.mark.asyncio
    async def test_get_ref(self):
        mixin = MockGitAPIMixin()
        mixin._api_get.return_value = (200, {"object": {"sha": "ref_sha_123"}}, {})

        sha = await mixin.get_ref("owner", "repo", "heads/main")
        assert sha == "ref_sha_123"


class TestMergeBranch:
    """Tests for merge_branch — wraps POST /repos/:o/:r/merges.

    Covers all four response paths:
      - 201: merge commit created (most common)
      - 204: branches already up to date (no-op)
      - 409: conflict requiring manual resolution
      - other: generic failure
    """

    @pytest.mark.asyncio
    async def test_merge_success_returns_commit_dict(self):
        mixin = MockGitAPIMixin()
        merge_commit = {
            "sha": "merge_sha_xyz",
            "commit": {"message": "Merge branch 'main' into feature"},
        }
        mixin._api_post.return_value = (201, merge_commit, {})

        result = await mixin.merge_branch(
            "owner", "repo", base="feature", head="main"
        )

        assert result == merge_commit
        mixin._api_post.assert_called_once_with(
            "/repos/owner/repo/merges",
            json_body={"base": "feature", "head": "main"},
        )

    @pytest.mark.asyncio
    async def test_merge_success_with_custom_message(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"sha": "sha"}, {})

        await mixin.merge_branch(
            "owner",
            "repo",
            base="feat",
            head="main",
            commit_message="Sync with main",
        )
        body = mixin._api_post.call_args[1]["json_body"]
        assert body["commit_message"] == "Sync with main"

    @pytest.mark.asyncio
    async def test_merge_success_omits_message_when_none(self):
        """If commit_message is None, the field must NOT be sent (lets GitHub
        auto-generate the default)."""
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"sha": "sha"}, {})

        await mixin.merge_branch("owner", "repo", base="feat", head="main")
        body = mixin._api_post.call_args[1]["json_body"]
        assert "commit_message" not in body

    @pytest.mark.asyncio
    async def test_merge_already_up_to_date_returns_none(self):
        """HTTP 204 means the branches are already in sync — no merge needed."""
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (204, None, {})

        result = await mixin.merge_branch(
            "owner", "repo", base="feature", head="main"
        )
        assert result is None

    @pytest.mark.asyncio
    async def test_merge_conflict_raises_specific_exception(self):
        """HTTP 409 must surface as MergeConflictError, not generic RuntimeError —
        callers rely on catching this specifically to give the agent a useful
        manual-resolution message."""
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (409, {"message": "Merge conflict"}, {})

        with pytest.raises(MergeConflictError) as exc_info:
            await mixin.merge_branch(
                "owner", "repo", base="feature", head="main"
            )
        msg = str(exc_info.value)
        assert "feature" in msg
        assert "main" in msg
        assert "owner/repo" in msg
        # MergeConflictError must be a RuntimeError subclass for back-compat
        assert isinstance(exc_info.value, RuntimeError)

    @pytest.mark.asyncio
    async def test_merge_other_failure_raises_runtime_error(self):
        """Non-201/204/409 responses must raise plain RuntimeError, not
        MergeConflictError (otherwise the conflict handler would falsely
        catch unrelated errors like 'branch not found')."""
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (404, "Not Found", {})

        with pytest.raises(RuntimeError) as exc_info:
            await mixin.merge_branch(
                "owner", "repo", base="feature", head="missing"
            )
        # Must NOT be a MergeConflictError
        assert not isinstance(exc_info.value, MergeConflictError)


class TestCreatePullRequest:

    @pytest.mark.asyncio
    async def test_create_pull_request(self):
        mixin = MockGitAPIMixin()
        pr_data = {"html_url": "https://github.com/o/r/pull/1", "number": 1}
        mixin._api_post.return_value = (201, pr_data, {})

        result = await mixin.create_pull_request(
            "owner", "repo", "My PR", "Description", "feature", "main"
        )
        assert result["html_url"] == "https://github.com/o/r/pull/1"

    @pytest.mark.asyncio
    async def test_create_pull_request_draft(self):
        mixin = MockGitAPIMixin()
        mixin._api_post.return_value = (201, {"html_url": "url", "number": 1}, {})

        await mixin.create_pull_request(
            "owner", "repo", "WIP", "wip", "feat", "main", draft=True
        )
        call_body = mixin._api_post.call_args[1]["json_body"]
        assert call_body["draft"] is True


class TestCommitFilesViaApi:

    @pytest.mark.asyncio
    async def test_full_commit_flow(self):
        mixin = MockGitAPIMixin()

        # Mock the sequential API calls
        mixin._api_get.return_value = (200, {"tree": {"sha": "base_tree_sha"}}, {})
        mixin._api_post.side_effect = [
            (201, {"sha": "blob_sha_1"}, {}),  # create_blob for file1
            (201, {"sha": "blob_sha_2"}, {}),  # create_blob for file2
            (201, {"sha": "new_tree_sha"}, {}),  # create_tree
            (201, {"sha": "new_commit_sha"}, {}),  # create_commit
        ]
        mixin._api_patch.return_value = (200, {}, {})  # update_ref

        changes = [
            FileChange(path="file1.py", content="print('hello')"),
            FileChange(path="file2.py", content="print('world')"),
        ]

        commit_sha = await mixin.commit_files_via_api(
            "owner", "repo", "feature/test", "test commit", changes, "parent_sha"
        )

        assert commit_sha == "new_commit_sha"

    @pytest.mark.asyncio
    async def test_commit_with_deleted_file(self):
        mixin = MockGitAPIMixin()

        mixin._api_get.return_value = (200, {"tree": {"sha": "base_tree"}}, {})
        mixin._api_post.side_effect = [
            (201, {"sha": "new_tree"}, {}),  # create_tree (no blobs for deleted)
            (201, {"sha": "new_commit"}, {}),  # create_commit
        ]
        mixin._api_patch.return_value = (200, {}, {})

        changes = [FileChange(path="removed.py", content=None)]

        commit_sha = await mixin.commit_files_via_api(
            "owner", "repo", "main", "delete file", changes, "parent"
        )
        assert commit_sha == "new_commit"

    @pytest.mark.asyncio
    async def test_commit_empty_changes_raises(self):
        mixin = MockGitAPIMixin()

        with pytest.raises(ValueError, match="No changes to commit"):
            await mixin.commit_files_via_api(
                "owner", "repo", "main", "empty", [], "parent"
            )

    @pytest.mark.asyncio
    async def test_new_branch_fallback_to_create_ref(self):
        """If update_ref fails (branch doesn't exist), should create_ref."""
        mixin = MockGitAPIMixin()

        mixin._api_get.return_value = (200, {"tree": {"sha": "base_tree"}}, {})
        mixin._api_post.side_effect = [
            (201, {"sha": "blob_sha"}, {}),  # create_blob
            (201, {"sha": "tree_sha"}, {}),  # create_tree
            (201, {"sha": "commit_sha"}, {}),  # create_commit
            (201, {"ref": "refs/heads/new-branch"}, {}),  # create_ref (fallback)
        ]
        # update_ref fails with 422
        mixin._api_patch.return_value = (422, "Reference does not exist", {})

        changes = [FileChange(path="f.py", content="x")]
        commit_sha = await mixin.commit_files_via_api(
            "owner", "repo", "new-branch", "first commit", changes, "parent"
        )
        assert commit_sha == "commit_sha"

    @pytest.mark.asyncio
    async def test_large_file_rejected(self):
        mixin = MockGitAPIMixin()

        # 101 MB content
        large_content = "x" * (101 * 1024 * 1024)
        changes = [FileChange(path="huge.bin", content=large_content)]

        with pytest.raises(ValueError, match="exceeds GitHub's 100MB blob limit"):
            await mixin.commit_files_via_api(
                "owner", "repo", "main", "add huge file", changes, "parent"
            )

    @pytest.mark.asyncio
    async def test_binary_file_uses_base64(self):
        mixin = MockGitAPIMixin()

        mixin._api_get.return_value = (200, {"tree": {"sha": "base_tree"}}, {})
        mixin._api_post.side_effect = [
            (201, {"sha": "blob_sha"}, {}),  # create_blob
            (201, {"sha": "tree_sha"}, {}),  # create_tree
            (201, {"sha": "commit_sha"}, {}),  # create_commit
        ]
        mixin._api_patch.return_value = (200, {}, {})

        changes = [FileChange(path="image.png", content=b"\x89PNG\r\n", encoding="base64")]
        await mixin.commit_files_via_api(
            "owner", "repo", "main", "add image", changes, "parent"
        )

        # First _api_post call should be create_blob with base64 encoding
        blob_call = mixin._api_post.call_args_list[0]
        assert blob_call[1]["json_body"]["encoding"] == "base64"
