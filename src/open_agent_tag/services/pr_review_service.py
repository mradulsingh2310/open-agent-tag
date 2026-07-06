"""PR Review service — business logic for PR reviews, comments, fixes."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.db.models.enums import (
    ConversationSource,
    PRReviewIterationSource,
    PRReviewIterationStatus,
    PRReviewStatus,
)
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.pr_review_repo import PrReviewRepository

log = logging.getLogger("open_agent_tag.services.pr_review")


def _github_state_to_status(state: str, merged: bool = False, draft: bool = False) -> PRReviewStatus:
    if merged:
        return PRReviewStatus.MERGED
    if draft:
        return PRReviewStatus.DRAFT
    if state == "closed":
        return PRReviewStatus.CLOSED
    return PRReviewStatus.OPEN


class PrReviewService:
    def __init__(self, session: AsyncSession, github_client: Any) -> None:
        self.session = session
        self.github_client = github_client
        self.pr_repo = PrReviewRepository(session)
        self.conv_repo = ConversationRepository(session)

    async def list_repos_with_counts(self) -> list[dict]:
        """List configured repos with open PR counts from DB."""
        # Get repos from github client's repo map
        repos = []
        for name, (owner, slug) in self.github_client._repo_map.items():
            repos.append({
                "name": name,
                "github_owner": owner,
                "github_repo": slug,
            })
        return repos

    async def list_prs(
        self,
        *,
        status: str | None = None,
        repo_name: str | None = None,
        author: str | None = None,
        sort: str = "updated",
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        """List PRs with optional filters. Fetches from GitHub and syncs to DB."""
        # If we have a specific repo, fetch from GitHub and upsert
        repos_to_query = []
        if repo_name:
            repos_to_query = [repo_name]
        else:
            repos_to_query = list(self.github_client._repo_map.keys())

        all_prs = []
        github_state = status if status in ("open", "closed") else "open"

        for rname in repos_to_query:
            try:
                owner, slug = self.github_client._resolve(rname)
                gh_status, data, _headers = await self.github_client._api_get(
                    f"/repos/{owner}/{slug}/pulls",
                    state=github_state,
                    per_page="30",
                    sort="updated",
                    direction="desc",
                )
                if gh_status != 200:
                    continue

                for pr_data in data:
                    pr_status = _github_state_to_status(
                        pr_data.get("state", "open"),
                        merged=pr_data.get("merged", False),
                        draft=pr_data.get("draft", False),
                    )
                    if author and pr_data.get("user", {}).get("login") != author:
                        continue
                    if status == "merged" and pr_status != PRReviewStatus.MERGED:
                        continue
                    if status == "draft" and pr_status != PRReviewStatus.DRAFT:
                        continue

                    # Upsert into DB
                    await self.pr_repo.upsert_pr(
                        repo_name=rname,
                        github_owner=owner,
                        github_repo=slug,
                        pr_number=pr_data["number"],
                        title=pr_data.get("title"),
                        status=pr_status,
                        author_login=pr_data.get("user", {}).get("login"),
                        head_branch=pr_data.get("head", {}).get("ref"),
                        base_branch=pr_data.get("base", {}).get("ref"),
                        head_sha=pr_data.get("head", {}).get("sha"),
                        github_url=pr_data.get("html_url"),
                    )

                    all_prs.append({
                        "repo_name": rname,
                        "pr_number": pr_data["number"],
                        "title": pr_data.get("title"),
                        "status": pr_status.value,
                        "author_login": pr_data.get("user", {}).get("login"),
                        "author_avatar_url": pr_data.get("user", {}).get("avatar_url"),
                        "head_branch": pr_data.get("head", {}).get("ref"),
                        "base_branch": pr_data.get("base", {}).get("ref"),
                        "updated_at": pr_data.get("updated_at"),
                        "additions": pr_data.get("additions", 0),
                        "deletions": pr_data.get("deletions", 0),
                        "file_count": pr_data.get("changed_files", 0),
                        "github_url": pr_data.get("html_url"),
                    })
            except Exception:
                log.exception("Failed to fetch PRs for %s", rname)
                continue

        await self.session.flush()
        return all_prs[:limit]

    async def get_pr_detail(
        self,
        repo_name: str,
        pr_number: int,
        user_id: int,
    ) -> dict | None:
        """Get full PR detail: fresh from GitHub + DB iterations."""
        pr_data = await self.github_client.get_pr_raw(repo_name, pr_number)
        if not pr_data:
            return None

        owner, slug = self.github_client._resolve(repo_name)
        pr_status = _github_state_to_status(
            pr_data.get("state", "open"),
            merged=pr_data.get("merged", False),
            draft=pr_data.get("draft", False),
        )

        # Upsert PR in DB
        pr_review = await self.pr_repo.upsert_pr(
            repo_name=repo_name,
            github_owner=owner,
            github_repo=slug,
            pr_number=pr_number,
            title=pr_data.get("title"),
            status=pr_status,
            author_login=pr_data.get("user", {}).get("login"),
            head_branch=pr_data.get("head", {}).get("ref"),
            base_branch=pr_data.get("base", {}).get("ref"),
            head_sha=pr_data.get("head", {}).get("sha"),
            github_url=pr_data.get("html_url"),
        )
        await self.session.flush()

        # Record user view
        await self.pr_repo.record_view(user_id, pr_review.id)

        # Get iterations
        iterations = await self.pr_repo.list_iterations(pr_review.id)

        return {
            "pr": {
                "id": str(pr_review.id),
                "repo_name": repo_name,
                "github_owner": owner,
                "github_repo": slug,
                "pr_number": pr_number,
                "title": pr_data.get("title"),
                "body": pr_data.get("body"),
                "status": pr_status.value,
                "author_login": pr_data.get("user", {}).get("login"),
                "author_avatar_url": pr_data.get("user", {}).get("avatar_url"),
                "head_branch": pr_data.get("head", {}).get("ref"),
                "base_branch": pr_data.get("base", {}).get("ref"),
                "head_sha": pr_data.get("head", {}).get("sha"),
                "github_url": pr_data.get("html_url"),
                "additions": pr_data.get("additions", 0),
                "deletions": pr_data.get("deletions", 0),
                "changed_files": pr_data.get("changed_files", 0),
                "created_at": pr_data.get("created_at"),
                "updated_at": pr_data.get("updated_at"),
            },
            "iterations": [
                {
                    "id": str(it.id),
                    "conversation_id": str(it.conversation_id),
                    "source": it.source,
                    "head_sha": it.head_sha,
                    "status": it.status,
                    "summary": it.summary,
                    "comment_count": it.comment_count,
                    "created_at": it.created_at.isoformat() if it.created_at else None,
                }
                for it in iterations
            ],
        }

    async def get_pr_comments(
        self,
        repo_name: str,
        pr_number: int,
        *,
        agent_only: bool = False,
        severity: list[str] | None = None,
        resolved: bool | None = None,
    ) -> list[dict]:
        """Get PR comments with thread info from GitHub."""
        threads = await self.github_client.get_review_threads(repo_name, pr_number)

        if resolved is not None:
            threads = [t for t in threads if t["is_resolved"] == resolved]

        if agent_only:
            bot_login = "open-agent-tag-app[bot]"
            threads = [t for t in threads if t["author"] == bot_login]

        if severity:
            # Filter by severity keywords in body
            def has_severity(comment: dict) -> bool:
                body_lower = comment.get("body", "").lower()
                for sev in severity:
                    if sev.lower() in body_lower:
                        return True
                return False
            threads = [t for t in threads if has_severity(t)]

        return threads

    async def create_review_iteration(
        self,
        repo_name: str,
        pr_number: int,
        source: PRReviewIterationSource,
        user_id: int,
    ) -> tuple[int, int, int]:
        """Create a review iteration with a hidden conversation.

        Returns (pr_review_id, iteration_id, conversation_id).
        """
        # Ensure PR exists in DB
        pr_review = await self.pr_repo.get_pr_by_repo(repo_name, pr_number)
        if not pr_review:
            # Fetch from GitHub and create
            pr_data = await self.github_client.get_pr_raw(repo_name, pr_number)
            if not pr_data:
                raise ValueError(f"PR #{pr_number} not found in {repo_name}")
            owner, slug = self.github_client._resolve(repo_name)
            pr_review = await self.pr_repo.upsert_pr(
                repo_name=repo_name,
                github_owner=owner,
                github_repo=slug,
                pr_number=pr_number,
                title=pr_data.get("title"),
                status=_github_state_to_status(
                    pr_data.get("state", "open"),
                    merged=pr_data.get("merged", False),
                    draft=pr_data.get("draft", False),
                ),
                author_login=pr_data.get("user", {}).get("login"),
                head_branch=pr_data.get("head", {}).get("ref"),
                base_branch=pr_data.get("base", {}).get("ref"),
                head_sha=pr_data.get("head", {}).get("sha"),
                github_url=pr_data.get("html_url"),
            )

        # Create hidden conversation
        conv = await self.conv_repo.create(
            owner_id=user_id,
            source=ConversationSource.REVIEW,
            title=f"Review: {repo_name} #{pr_number}",
        )

        # Create iteration
        iteration = await self.pr_repo.create_iteration(
            pr_review_id=pr_review.id,
            conversation_id=conv.id,
            source=source,
            triggered_by_user_id=user_id,
            head_sha=pr_review.head_sha,
        )

        await self.session.flush()
        return pr_review.id, iteration.id, conv.id

    async def resolve_comment(self, repo_name: str, pr_number: int, thread_id: str) -> dict:
        """Resolve a GitHub review thread."""
        return await self.github_client.resolve_review_thread(repo_name, pr_number, thread_id)

    async def unresolve_comment(self, repo_name: str, pr_number: int, thread_id: str) -> dict:
        """Unresolve a GitHub review thread."""
        return await self.github_client.unresolve_review_thread(repo_name, pr_number, thread_id)

    async def reply_to_comment(
        self,
        repo_name: str,
        pr_number: int,
        comment_id: int,
        body: str,
    ) -> str:
        """Post a reply to a PR review comment."""
        return await self.github_client.reply_to_review_comment(repo_name, pr_number, comment_id, body)

    async def register_review(
        self,
        repo_name: str,
        pr_number: int,
        *,
        conversation_id: int,
        source: PRReviewIterationSource,
        user_id: int | None = None,
    ) -> dict:
        """Register a PR review iteration in the DB.

        Shared entry point used by the webhook path, the MCP tool handler
        (Slack/Chat), and potentially the web trigger. Fetches PR metadata
        from GitHub, upserts the pr_reviews row, and creates a
        pr_review_iterations row linked to the given conversation.

        Returns {"iteration_id": str, "pr_review_id": str}.
        """
        pr_data = await self.github_client.get_pr_raw(repo_name, pr_number)
        if not pr_data:
            raise ValueError(f"PR #{pr_number} not found in {repo_name}")

        owner, slug = self.github_client._resolve(repo_name)
        pr_status = _github_state_to_status(
            pr_data.get("state", "open"),
            merged=pr_data.get("merged", False),
            draft=pr_data.get("draft", False),
        )

        pr_review = await self.pr_repo.upsert_pr(
            repo_name=repo_name,
            github_owner=owner,
            github_repo=slug,
            pr_number=pr_number,
            title=pr_data.get("title"),
            status=pr_status,
            author_login=pr_data.get("user", {}).get("login"),
            head_branch=pr_data.get("head", {}).get("ref"),
            base_branch=pr_data.get("base", {}).get("ref"),
            head_sha=pr_data.get("head", {}).get("sha"),
            github_url=pr_data.get("html_url"),
        )

        iteration = await self.pr_repo.create_iteration(
            pr_review_id=pr_review.id,
            conversation_id=conversation_id,
            source=source,
            triggered_by_user_id=user_id,
            head_sha=pr_data.get("head", {}).get("sha"),
        )

        await self.pr_repo.update_iteration_status(
            iteration.id, PRReviewIterationStatus.RUNNING,
        )

        await self.session.flush()
        log.info(
            "Registered PR review iteration %s for %s #%s (source=%s)",
            iteration.id, repo_name, pr_number, source.value,
        )
        return {"iteration_id": str(iteration.id), "pr_review_id": str(pr_review.id)}

    async def get_pr_files(self, repo_name: str, pr_number: int) -> dict:
        """Get structured file list with parsed diff hunks."""
        from open_agent_tag.services.diff_parser import (
            hunk_to_dict,
            infer_language,
            is_binary,
            parse_unified_diff,
        )

        files_raw = await self.github_client.get_pr_files_list(repo_name, pr_number)

        # viewerViewedState requires user OAuth — gracefully degrade for App tokens
        try:
            viewed_states = await self.github_client.get_files_viewed_state(repo_name, pr_number)
        except Exception:
            log.debug("Could not fetch file viewed states (expected with App tokens)")
            viewed_states = {}

        total_additions = 0
        total_deletions = 0
        files = []

        for f in files_raw:
            filename = f.get("filename", "")
            additions = f.get("additions", 0)
            deletions = f.get("deletions", 0)
            total_additions += additions
            total_deletions += deletions

            patch = f.get("patch")
            hunks = parse_unified_diff(patch)

            files.append({
                "filename": filename,
                "status": f.get("status", "modified"),
                "additions": additions,
                "deletions": deletions,
                "patch": patch,
                "hunks": [hunk_to_dict(h) for h in hunks],
                "previous_filename": f.get("previous_filename"),
                "binary": is_binary(filename) or f.get("status") == "removed" and not patch,
                "language": infer_language(filename),
                "viewer_viewed_state": viewed_states.get(filename, "UNVIEWED"),
            })

        return {
            "files": files,
            "total_additions": total_additions,
            "total_deletions": total_deletions,
            "total_files": len(files),
        }

    async def get_pr_commits(self, repo_name: str, pr_number: int) -> dict:
        """Get commits in a PR."""
        pr_data = await self.github_client.get_pr_raw(repo_name, pr_number)
        commits_raw = await self.github_client.get_pr_commits(repo_name, pr_number)

        commits = []
        for c in commits_raw:
            commit_data = c.get("commit", {})
            author = c.get("author") or {}
            commits.append({
                "sha": c.get("sha", ""),
                "short_sha": c.get("sha", "")[:7],
                "message": commit_data.get("message", ""),
                "author_login": author.get("login", commit_data.get("author", {}).get("name", "")),
                "author_avatar_url": author.get("avatar_url"),
                "date": commit_data.get("author", {}).get("date", ""),
            })

        return {
            "commits": commits,
            "base_sha": pr_data.get("base", {}).get("sha", "") if pr_data else "",
            "head_sha": pr_data.get("head", {}).get("sha", "") if pr_data else "",
        }

    async def compare_commits(self, repo_name: str, base_sha: str, head_sha: str) -> dict:
        """Get file diffs between two specific commits."""
        from open_agent_tag.services.diff_parser import (
            hunk_to_dict,
            infer_language,
            is_binary,
            parse_unified_diff,
        )

        comparison = await self.github_client.compare_commits(repo_name, base_sha, head_sha)
        files = []

        for f in comparison.get("files", []):
            filename = f.get("filename", "")
            patch = f.get("patch")
            hunks = parse_unified_diff(patch)

            files.append({
                "filename": filename,
                "status": f.get("status", "modified"),
                "additions": f.get("additions", 0),
                "deletions": f.get("deletions", 0),
                "patch": patch,
                "hunks": [hunk_to_dict(h) for h in hunks],
                "previous_filename": f.get("previous_filename"),
                "binary": is_binary(filename),
                "language": infer_language(filename),
                "viewer_viewed_state": "UNVIEWED",
            })

        return {
            "files": files,
            "total_additions": sum(f["additions"] for f in files),
            "total_deletions": sum(f["deletions"] for f in files),
            "total_files": len(files),
        }

    async def merge_pr(
        self,
        repo_name: str,
        pr_number: int,
        strategy: str,
        commit_title: str | None = None,
        commit_message: str | None = None,
        sha: str | None = None,
    ) -> dict:
        """Merge a PR."""
        return await self.github_client.merge_pr(
            repo_name, pr_number, strategy, commit_title, commit_message, sha,
        )

    async def mark_file_viewed(self, repo_name: str, pr_number: int, path: str) -> dict:
        """Mark a file as viewed."""
        return await self.github_client.mark_file_viewed(repo_name, pr_number, path)

    async def unmark_file_viewed(self, repo_name: str, pr_number: int, path: str) -> dict:
        """Unmark a file as viewed."""
        return await self.github_client.unmark_file_viewed(repo_name, pr_number, path)

    async def submit_review(
        self,
        repo_name: str,
        pr_number: int,
        event: str,
        body: str,
        comments: list[dict] | None = None,
    ) -> dict:
        """Submit a formal human review."""
        result = await self.github_client.post_review(
            repo_name, pr_number, body, event, comments or [],
        )
        return {"result": result}

    async def create_inline_comment(
        self,
        repo_name: str,
        pr_number: int,
        path: str,
        line: int,
        body: str,
        side: str = "RIGHT",
        start_line: int | None = None,
    ) -> dict:
        """Create an inline comment on a diff line."""
        return await self.github_client.create_inline_comment(
            repo_name, pr_number, path, line, body, side, start_line,
        )

    async def update_pr_on_github(
        self,
        repo_name: str,
        pr_number: int,
        *,
        title: str | None = None,
        description: str | None = None,
    ) -> dict | None:
        """Update PR title/description on GitHub."""
        return await self.github_client.update_pr(repo_name, pr_number, title=title, body=description)
