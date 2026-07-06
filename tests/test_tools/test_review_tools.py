"""Tests for PR review tool schemas, validation, and dispatcher handlers."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from open_agent_tag.tools.schemas import (
    _TOOL_DESCRIPTIONS,
    _TOOL_GROUPS,
    _TOOL_SCHEMAS,
    _validate_tool_args,
    build_tool_catalog,
)

# ── Schema registration tests ──────────────────────────────────────


class TestReviewToolSchemas:
    """Verify all 4 new review tools are properly registered."""

    NEW_TOOLS = [
        "post_pr_review",
        "get_pr_review_comments",
        "reply_to_pr_comment",
        "get_pr_files_list",
    ]

    def test_all_new_tools_have_schemas(self):
        for tool in self.NEW_TOOLS:
            assert tool in _TOOL_SCHEMAS, f"{tool} missing from _TOOL_SCHEMAS"

    def test_all_new_tools_have_descriptions(self):
        for tool in self.NEW_TOOLS:
            assert tool in _TOOL_DESCRIPTIONS, f"{tool} missing from _TOOL_DESCRIPTIONS"
            assert len(_TOOL_DESCRIPTIONS[tool]) > 10, f"{tool} description too short"

    def test_all_new_tools_in_github_group(self):
        github_tools = _TOOL_GROUPS["github"]
        for tool in self.NEW_TOOLS:
            assert tool in github_tools, f"{tool} missing from github tool group"

    def test_new_tools_appear_in_catalog(self):
        catalog = build_tool_catalog()
        for tool in self.NEW_TOOLS:
            assert tool in catalog, f"{tool} missing from tool catalog output"


class TestReviewToolValidation:
    """Validate schemas for the new review tools."""

    def test_post_pr_review_valid(self):
        result = _validate_tool_args(
            "post_pr_review",
            {
                "repo": "backend",
                "pr_number": 42,
                "body": "Summary",
                "event": "COMMENT",
                "comments": [{"path": "a.py", "line": 1, "body": "issue"}],
            },
        )
        assert result is None

    def test_post_pr_review_missing_body(self):
        result = _validate_tool_args(
            "post_pr_review",
            {"repo": "backend", "pr_number": 42, "event": "COMMENT", "comments": []},
        )
        assert result is not None
        assert "Missing required" in result

    def test_post_pr_review_wrong_type(self):
        result = _validate_tool_args(
            "post_pr_review",
            {
                "repo": "backend",
                "pr_number": "not-int",
                "body": "x",
                "event": "COMMENT",
                "comments": [],
            },
        )
        assert result is not None
        assert "must be integer" in result

    def test_get_pr_review_comments_valid(self):
        result = _validate_tool_args(
            "get_pr_review_comments", {"repo": "backend", "pr_number": 42}
        )
        assert result is None

    def test_reply_to_pr_comment_valid(self):
        result = _validate_tool_args(
            "reply_to_pr_comment",
            {"repo": "backend", "pr_number": 42, "comment_id": 100, "body": "thanks"},
        )
        assert result is None

    def test_reply_to_pr_comment_missing_comment_id(self):
        result = _validate_tool_args(
            "reply_to_pr_comment",
            {"repo": "backend", "pr_number": 42, "body": "thanks"},
        )
        assert result is not None
        assert "comment_id" in result

    def test_get_pr_files_list_valid(self):
        result = _validate_tool_args(
            "get_pr_files_list", {"repo": "backend", "pr_number": 42}
        )
        assert result is None


# ── Dispatcher handler tests ───────────────────────────────────────


class TestReviewDispatcherHandlers:
    """Tests for the 5 new dispatcher handlers."""

    @pytest.fixture
    def dispatcher(self):
        from open_agent_tag.tools.dispatcher import ToolDispatcher

        mock_github = MagicMock()
        mock_github.post_review = AsyncMock()
        mock_github.get_review_comments = AsyncMock()
        mock_github.reply_to_review_comment = AsyncMock()
        mock_github.get_pr_files_list = AsyncMock()

        d = ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            github_client=mock_github,
        )
        return d

    @pytest.fixture
    def dispatcher_no_github(self):
        from open_agent_tag.tools.dispatcher import ToolDispatcher

        return ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            github_client=None,
        )

    @pytest.mark.asyncio
    async def test_handle_post_pr_review(self, dispatcher):
        dispatcher._github.post_review.return_value = "Review posted with 2 inline comment(s)."
        result = await dispatcher._handle_post_pr_review({
            "repo": "backend",
            "pr_number": 42,
            "body": "Summary",
            "event": "COMMENT",
            "comments": [{"path": "a.py", "line": 1, "body": "issue"}],
        })
        assert "Review posted" in result
        dispatcher._github.post_review.assert_called_once_with(
            repo="backend",
            pr_number=42,
            body="Summary",
            event="COMMENT",
            comments=[{"path": "a.py", "line": 1, "body": "issue"}],
        )

    @pytest.mark.asyncio
    async def test_handle_post_pr_review_no_github(self, dispatcher_no_github):
        result = await dispatcher_no_github._handle_post_pr_review({
            "repo": "backend", "pr_number": 42, "body": "x", "event": "COMMENT", "comments": []
        })
        assert "not available" in result

    @pytest.mark.asyncio
    async def test_handle_get_pr_review_comments(self, dispatcher):
        dispatcher._github.get_review_comments.return_value = "• Comment #100 by alice"
        result = await dispatcher._handle_get_pr_review_comments({
            "repo": "backend", "pr_number": 42
        })
        assert "Comment #100" in result

    @pytest.mark.asyncio
    async def test_handle_get_pr_review_comments_no_github(self, dispatcher_no_github):
        result = await dispatcher_no_github._handle_get_pr_review_comments({
            "repo": "backend", "pr_number": 42
        })
        assert "not available" in result

    @pytest.mark.asyncio
    async def test_handle_reply_to_pr_comment(self, dispatcher):
        dispatcher._github.reply_to_review_comment.return_value = "Reply posted to comment #100."
        result = await dispatcher._handle_reply_to_pr_comment({
            "repo": "backend", "pr_number": 42, "comment_id": 100, "body": "Thanks!"
        })
        assert "Reply posted" in result
        dispatcher._github.reply_to_review_comment.assert_called_once_with(
            repo="backend", pr_number=42, comment_id=100, body="Thanks!"
        )

    @pytest.mark.asyncio
    async def test_handle_reply_to_pr_comment_no_github(self, dispatcher_no_github):
        result = await dispatcher_no_github._handle_reply_to_pr_comment({
            "repo": "backend", "pr_number": 42, "comment_id": 100, "body": "test"
        })
        assert "not available" in result

    @pytest.mark.asyncio
    async def test_handle_get_pr_files_list(self, dispatcher):
        dispatcher._github.get_pr_files_list.return_value = [
            {"filename": "src/main.py", "status": "modified", "additions": 10, "deletions": 2},
            {"filename": "README.md", "status": "modified", "additions": 1, "deletions": 0},
        ]
        result = await dispatcher._handle_get_pr_files_list({
            "repo": "backend", "pr_number": 42
        })
        parsed = json.loads(result)
        assert len(parsed) == 2
        assert parsed[0]["filename"] == "src/main.py"
        assert parsed[0]["additions"] == 10

    @pytest.mark.asyncio
    async def test_handle_get_pr_files_list_empty(self, dispatcher):
        dispatcher._github.get_pr_files_list.return_value = []
        result = await dispatcher._handle_get_pr_files_list({
            "repo": "backend", "pr_number": 42
        })
        assert "No files found" in result

    @pytest.mark.asyncio
    async def test_handle_get_pr_files_list_no_github(self, dispatcher_no_github):
        result = await dispatcher_no_github._handle_get_pr_files_list({
            "repo": "backend", "pr_number": 42
        })
        assert "not available" in result
