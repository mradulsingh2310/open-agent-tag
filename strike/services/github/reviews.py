"""GitHub Reviews mixin — PR review operations."""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger("strike.github.reviews")


class GitHubReviewsMixin:
    """Mixin providing PR review operations (post reviews, read/reply to comments)."""

    async def post_review(
        self,
        repo: str,
        pr_number: int,
        body: str,
        event: str,
        comments: list[dict[str, Any]],
    ) -> str:
        """Post a PR review with inline comments.

        Each comment dict should have: path, line, body.
        Optional: side (default "RIGHT"), start_line for multi-line.
        """
        owner, slug = self._resolve(repo)

        # Build the review payload
        review_comments = []
        for c in comments:
            comment = {
                "path": c["path"],
                "body": c["body"],
                "side": c.get("side", "RIGHT"),
            }
            if "start_line" in c and c["start_line"] != c.get("line"):
                comment["start_line"] = c["start_line"]
                comment["line"] = c["line"]
                comment["start_side"] = c.get("start_side", "RIGHT")
            else:
                comment["line"] = c["line"]
            review_comments.append(comment)

        payload = {
            "body": body,
            "event": event,
            "comments": review_comments,
        }

        status, data, headers = await self._api_post(
            f"/repos/{owner}/{slug}/pulls/{pr_number}/reviews",
            json_body=payload,
        )
        if status not in (200, 201):
            return self._format_error(status, data, headers)

        review_url = data.get("html_url", "")
        comment_count = len(review_comments)
        return f"Review posted with {comment_count} inline comment(s). URL: {review_url}"

    async def get_review_comments(self, repo: str, pr_number: int) -> str:
        """Fetch all review comments on a PR."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls/{pr_number}/comments",
            per_page="100",
        )
        if status != 200:
            return self._format_error(status, data, headers)

        if not data:
            return f"No review comments on PR #{pr_number}."

        lines = []
        for c in data:
            user = c.get("user", {}).get("login", "unknown")
            path = c.get("path", "")
            line = c.get("line") or c.get("original_line") or "?"
            body = c.get("body", "")
            comment_id = c.get("id", "")
            created = (c.get("created_at") or "")[:10]
            lines.append(
                f"• Comment #{comment_id} by {user} on {path}:{line} ({created})\n"
                f"  {body[:300]}"
            )
        return "\n\n".join(lines)

    async def reply_to_review_comment(
        self, repo: str, pr_number: int, comment_id: int, body: str
    ) -> str:
        """Reply to a specific PR review comment."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_post(
            f"/repos/{owner}/{slug}/pulls/{pr_number}/comments/{comment_id}/replies",
            json_body={"body": body},
        )
        if status not in (200, 201):
            return self._format_error(status, data, headers)

        return f"Reply posted to comment #{comment_id}."
