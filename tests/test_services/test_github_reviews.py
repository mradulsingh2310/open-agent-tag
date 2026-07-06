"""Tests for open-agent-tag/services/github/reviews.py — GitHubReviewsMixin."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest


class FakeReviewsClient:
    """Minimal stub combining base methods + GitHubReviewsMixin for testing."""

    def __init__(self):
        self._repo_map = {"backend": ("acme-org", "backend")}
        self._api_get = AsyncMock()
        self._api_post = AsyncMock()

    def _resolve(self, repo_name: str) -> tuple[str, str]:
        result = self._repo_map.get(repo_name)
        if result:
            return result
        raise KeyError(f"Unknown repo '{repo_name}'")

    def _format_error(self, status, body, headers):
        return f"Error {status}: {body}"


# Dynamically mix in the real mixin
from open_agent_tag.services.github.reviews import GitHubReviewsMixin  # noqa: E402

# Attach mixin methods to FakeReviewsClient
for name in dir(GitHubReviewsMixin):
    if not name.startswith("_"):
        attr = getattr(GitHubReviewsMixin, name)
        if callable(attr):
            setattr(FakeReviewsClient, name, attr)


class TestPostReview:
    """Tests for GitHubReviewsMixin.post_review."""

    @pytest.fixture
    def client(self):
        return FakeReviewsClient()

    @pytest.mark.asyncio
    async def test_post_review_success(self, client):
        client._api_post.return_value = (
            200,
            {"html_url": "https://github.com/acme-org/backend/pull/42#pullrequestreview-123"},
            {},
        )
        result = await client.post_review(
            repo="backend",
            pr_number=42,
            body="## Summary\nLooks good.",
            event="COMMENT",
            comments=[
                {"path": "src/main.py", "line": 10, "body": "Bug here"},
                {"path": "src/utils.py", "line": 5, "body": "Suggestion"},
            ],
        )
        assert "2 inline comment(s)" in result
        assert "https://github.com" in result

        # Verify API call
        call_args = client._api_post.call_args
        assert call_args[0][0] == "/repos/acme-org/backend/pulls/42/reviews"
        payload = call_args[1]["json_body"]
        assert payload["event"] == "COMMENT"
        assert len(payload["comments"]) == 2
        assert payload["comments"][0]["path"] == "src/main.py"
        assert payload["comments"][0]["line"] == 10

    @pytest.mark.asyncio
    async def test_post_review_with_multi_line_comment(self, client):
        client._api_post.return_value = (201, {"html_url": "https://example.com"}, {})
        await client.post_review(
            repo="backend",
            pr_number=1,
            body="Review",
            event="COMMENT",
            comments=[
                {"path": "a.py", "start_line": 5, "line": 10, "body": "Multi-line issue"},
            ],
        )
        payload = client._api_post.call_args[1]["json_body"]
        comment = payload["comments"][0]
        assert comment["start_line"] == 5
        assert comment["line"] == 10

    @pytest.mark.asyncio
    async def test_post_review_api_error(self, client):
        client._api_post.return_value = (422, "Validation failed", {})
        result = await client.post_review(
            repo="backend", pr_number=42, body="x", event="COMMENT", comments=[]
        )
        assert "Error 422" in result

    @pytest.mark.asyncio
    async def test_post_review_unknown_repo(self, client):
        with pytest.raises(KeyError, match="Unknown repo"):
            await client.post_review(
                repo="nonexistent", pr_number=1, body="x", event="COMMENT", comments=[]
            )


class TestGetReviewComments:
    """Tests for GitHubReviewsMixin.get_review_comments."""

    @pytest.fixture
    def client(self):
        return FakeReviewsClient()

    @pytest.mark.asyncio
    async def test_get_review_comments_success(self, client):
        client._api_get.return_value = (
            200,
            [
                {
                    "id": 100,
                    "user": {"login": "alice"},
                    "path": "src/main.py",
                    "line": 42,
                    "body": "This looks wrong",
                    "created_at": "2025-03-15T10:00:00Z",
                },
                {
                    "id": 101,
                    "user": {"login": "bob"},
                    "path": "src/utils.py",
                    "line": 7,
                    "body": "Consider using a set here instead",
                    "created_at": "2025-03-15T11:00:00Z",
                },
            ],
            {},
        )
        result = await client.get_review_comments(repo="backend", pr_number=42)
        assert "Comment #100" in result
        assert "alice" in result
        assert "src/main.py:42" in result
        assert "Comment #101" in result
        assert "bob" in result

    @pytest.mark.asyncio
    async def test_get_review_comments_empty(self, client):
        client._api_get.return_value = (200, [], {})
        result = await client.get_review_comments(repo="backend", pr_number=42)
        assert "No review comments" in result

    @pytest.mark.asyncio
    async def test_get_review_comments_api_error(self, client):
        client._api_get.return_value = (404, "Not found", {})
        result = await client.get_review_comments(repo="backend", pr_number=999)
        assert "Error 404" in result


class TestReplyToReviewComment:
    """Tests for GitHubReviewsMixin.reply_to_review_comment."""

    @pytest.fixture
    def client(self):
        return FakeReviewsClient()

    @pytest.mark.asyncio
    async def test_reply_success(self, client):
        client._api_post.return_value = (201, {"id": 200}, {})
        result = await client.reply_to_review_comment(
            repo="backend", pr_number=42, comment_id=100, body="Good point, will fix."
        )
        assert "Reply posted" in result
        assert "#100" in result

        call_args = client._api_post.call_args
        assert "/comments/100/replies" in call_args[0][0]
        assert call_args[1]["json_body"]["body"] == "Good point, will fix."

    @pytest.mark.asyncio
    async def test_reply_api_error(self, client):
        client._api_post.return_value = (403, "Forbidden", {})
        result = await client.reply_to_review_comment(
            repo="backend", pr_number=42, comment_id=100, body="test"
        )
        assert "Error 403" in result
