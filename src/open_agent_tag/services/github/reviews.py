"""GitHub Reviews mixin — PR review operations."""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger("open_agent_tag.github.reviews")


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

    async def post_issue_comment(self, repo: str, pr_number: int, body: str) -> str:
        """Post a regular comment on a PR (via the Issues API)."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_post(
            f"/repos/{owner}/{slug}/issues/{pr_number}/comments",
            json_body={"body": body},
        )
        if status not in (200, 201):
            return self._format_error(status, data, headers)
        return data.get("html_url", "Comment posted.")

    async def get_review_comment(self, repo: str, comment_id: int) -> dict | None:
        """Fetch a single review comment by ID."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls/comments/{comment_id}",
        )
        if status != 200:
            return None
        return data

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

    async def resolve_review_thread(self, repo: str, pr_number: int, thread_id: str) -> dict:
        """Resolve a PR review thread via the GraphQL API.

        GitHub REST API doesn't support resolving threads, so we use GraphQL.
        Returns {"success": True} or {"success": False, "error": "..."}.
        """
        query = """
        mutation ResolveThread($threadId: ID!) {
            resolveReviewThread(input: {threadId: $threadId}) {
                thread {
                    isResolved
                }
            }
        }
        """
        import aiohttp

        session = await self._get_session()
        url = "https://api.github.com/graphql"
        payload = {"query": query, "variables": {"threadId": thread_id}}

        async with session.post(url, json=payload) as resp:
            if resp.status != 200:
                body = await resp.text()
                return {"success": False, "error": f"GraphQL error ({resp.status}): {body[:200]}"}
            data = await resp.json()
            if "errors" in data:
                return {"success": False, "error": str(data["errors"][:2])}
            return {"success": True}

    async def unresolve_review_thread(self, repo: str, pr_number: int, thread_id: str) -> dict:
        """Unresolve a PR review thread via the GraphQL API."""
        query = """
        mutation UnresolveThread($threadId: ID!) {
            unresolveReviewThread(input: {threadId: $threadId}) {
                thread {
                    isResolved
                }
            }
        }
        """
        import aiohttp

        session = await self._get_session()
        url = "https://api.github.com/graphql"
        payload = {"query": query, "variables": {"threadId": thread_id}}

        async with session.post(url, json=payload) as resp:
            if resp.status != 200:
                body = await resp.text()
                return {"success": False, "error": f"GraphQL error ({resp.status}): {body[:200]}"}
            data = await resp.json()
            if "errors" in data:
                return {"success": False, "error": str(data["errors"][:2])}
            return {"success": True}

    async def get_files_viewed_state(self, repo: str, pr_number: int) -> dict[str, str]:
        """Get viewerViewedState for all files in a PR via GraphQL.

        Returns dict mapping filename -> "VIEWED" | "UNVIEWED" | "DISMISSED".
        """
        owner, slug = self._resolve(repo)
        query = """
        query PRFilesViewState($owner: String!, $repo: String!, $number: Int!, $cursor: String) {
            repository(owner: $owner, name: $repo) {
                pullRequest(number: $number) {
                    id
                    files(first: 100, after: $cursor) {
                        nodes {
                            path
                            viewerViewedState
                        }
                        pageInfo {
                            hasNextPage
                            endCursor
                        }
                    }
                }
            }
        }
        """
        session = await self._get_session()
        url = "https://api.github.com/graphql"
        result: dict[str, str] = {}
        cursor = None

        while True:
            variables = {"owner": owner, "repo": slug, "number": pr_number, "cursor": cursor}
            async with session.post(url, json={"query": query, "variables": variables}) as resp:
                if resp.status != 200:
                    break
                data = await resp.json()
                if "errors" in data:
                    break
                pr_data = data.get("data", {}).get("repository", {}).get("pullRequest", {})
                files = pr_data.get("files", {})
                for node in files.get("nodes", []):
                    path = node.get("path")
                    if path:
                        result[path] = node.get("viewerViewedState", "UNVIEWED")
                page_info = files.get("pageInfo", {})
                if page_info.get("hasNextPage"):
                    cursor = page_info["endCursor"]
                else:
                    break
        return result

    async def _get_pr_graphql_id(self, repo: str, pr_number: int) -> str | None:
        """Get the GraphQL node ID for a PR (needed for file viewed mutations)."""
        owner, slug = self._resolve(repo)
        query = """
        query PRNodeId($owner: String!, $repo: String!, $number: Int!) {
            repository(owner: $owner, name: $repo) {
                pullRequest(number: $number) { id }
            }
        }
        """
        session = await self._get_session()
        url = "https://api.github.com/graphql"
        async with session.post(url, json={"query": query, "variables": {"owner": owner, "repo": slug, "number": pr_number}}) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            return data.get("data", {}).get("repository", {}).get("pullRequest", {}).get("id")

    async def mark_file_viewed(self, repo: str, pr_number: int, path: str) -> dict:
        """Mark a file as viewed in a PR via GraphQL."""
        pr_id = await self._get_pr_graphql_id(repo, pr_number)
        if not pr_id:
            return {"success": False, "error": "Could not resolve PR GraphQL ID"}

        mutation = """
        mutation MarkFileAsViewed($pullRequestId: ID!, $path: String!) {
            markFileAsViewed(input: {pullRequestId: $pullRequestId, path: $path}) {
                pullRequest { id }
            }
        }
        """
        session = await self._get_session()
        url = "https://api.github.com/graphql"
        async with session.post(url, json={"query": mutation, "variables": {"pullRequestId": pr_id, "path": path}}) as resp:
            if resp.status != 200:
                body = await resp.text()
                return {"success": False, "error": f"GraphQL error ({resp.status}): {body[:200]}"}
            data = await resp.json()
            if "errors" in data:
                return {"success": False, "error": str(data["errors"][:2])}
            return {"success": True}

    async def unmark_file_viewed(self, repo: str, pr_number: int, path: str) -> dict:
        """Unmark a file as viewed in a PR via GraphQL."""
        pr_id = await self._get_pr_graphql_id(repo, pr_number)
        if not pr_id:
            return {"success": False, "error": "Could not resolve PR GraphQL ID"}

        mutation = """
        mutation UnmarkFileAsViewed($pullRequestId: ID!, $path: String!) {
            unmarkFileAsViewed(input: {pullRequestId: $pullRequestId, path: $path}) {
                pullRequest { id }
            }
        }
        """
        session = await self._get_session()
        url = "https://api.github.com/graphql"
        async with session.post(url, json={"query": mutation, "variables": {"pullRequestId": pr_id, "path": path}}) as resp:
            if resp.status != 200:
                body = await resp.text()
                return {"success": False, "error": f"GraphQL error ({resp.status}): {body[:200]}"}
            data = await resp.json()
            if "errors" in data:
                return {"success": False, "error": str(data["errors"][:2])}
            return {"success": True}

    async def create_inline_comment(
        self,
        repo: str,
        pr_number: int,
        path: str,
        line: int,
        body: str,
        side: str = "RIGHT",
        start_line: int | None = None,
    ) -> dict:
        """Create an inline review comment on a specific diff line."""
        owner, slug = self._resolve(repo)
        payload: dict[str, Any] = {
            "body": body,
            "path": path,
            "line": line,
            "side": side,
        }
        if start_line is not None and start_line != line:
            payload["start_line"] = start_line
            payload["start_side"] = side

        status, data, headers = await self._api_post(
            f"/repos/{owner}/{slug}/pulls/{pr_number}/comments",
            json_body=payload,
        )
        if status not in (200, 201):
            return {"error": self._format_error(status, data, headers)}
        return data

    async def get_review_threads(self, repo: str, pr_number: int) -> list[dict]:
        """Fetch all review comments with thread information (including resolved status).

        Returns list of comment dicts with additional 'is_resolved' and 'thread_id' fields.
        Uses GraphQL for thread resolution status.
        """
        owner, slug = self._resolve(repo)

        query = """
        query PRReviewThreads($owner: String!, $repo: String!, $number: Int!, $cursor: String) {
            repository(owner: $owner, name: $repo) {
                pullRequest(number: $number) {
                    reviewThreads(first: 100, after: $cursor) {
                        nodes {
                            id
                            isResolved
                            path
                            line
                            diffSide
                            comments(first: 50) {
                                nodes {
                                    id
                                    databaseId
                                    body
                                    author { login }
                                    createdAt
                                    updatedAt
                                    path
                                    line: originalLine
                                    diffHunk
                                }
                            }
                        }
                        pageInfo {
                            hasNextPage
                            endCursor
                        }
                    }
                }
            }
        }
        """

        session = await self._get_session()
        url = "https://api.github.com/graphql"
        threads = []
        cursor = None

        while True:
            variables = {"owner": owner, "repo": slug, "number": pr_number, "cursor": cursor}
            async with session.post(url, json={"query": query, "variables": variables}) as resp:
                if resp.status != 200:
                    log.error("GraphQL error fetching threads: %d", resp.status)
                    break
                data = await resp.json()
                if "errors" in data:
                    log.error("GraphQL errors: %s", data["errors"][:2])
                    break

                pr_data = data.get("data", {}).get("repository", {}).get("pullRequest", {})
                review_threads = pr_data.get("reviewThreads", {})

                for thread in review_threads.get("nodes", []):
                    thread_id = thread["id"]
                    is_resolved = thread["isResolved"]
                    for comment in thread.get("comments", {}).get("nodes", []):
                        threads.append({
                            "id": comment["databaseId"],
                            "body": comment["body"],
                            "author": comment.get("author", {}).get("login", "unknown"),
                            "path": comment.get("path") or thread.get("path"),
                            "line": comment.get("line") or thread.get("line"),
                            "diff_hunk": comment.get("diffHunk", ""),
                            "is_resolved": is_resolved,
                            "thread_id": thread_id,
                            "created_at": comment.get("createdAt"),
                            "updated_at": comment.get("updatedAt"),
                        })

                page_info = review_threads.get("pageInfo", {})
                if page_info.get("hasNextPage"):
                    cursor = page_info["endCursor"]
                else:
                    break

        return threads
