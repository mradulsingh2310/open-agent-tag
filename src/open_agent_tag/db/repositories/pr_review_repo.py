"""PR Review repository — CRUD for PR reviews, iterations, user views."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.db.models.enums import (
    PRFixRequestStatus,
    PRReviewIterationSource,
    PRReviewIterationStatus,
    PRReviewStatus,
)
from open_agent_tag.db.models.pr_review import PrFixRequest, PrReview, PrReviewIteration, PrUserView


class PrReviewRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ── PrReview CRUD ──────────────────────────────────────────────────

    async def upsert_pr(
        self,
        repo_name: str,
        github_owner: str,
        github_repo: str,
        pr_number: int,
        *,
        title: str | None = None,
        status: PRReviewStatus = PRReviewStatus.OPEN,
        author_login: str | None = None,
        head_branch: str | None = None,
        base_branch: str | None = None,
        head_sha: str | None = None,
        github_url: str | None = None,
    ) -> PrReview:
        """Create or update a PR review row. Returns the upserted PrReview."""
        stmt = pg_insert(PrReview).values(
            repo_name=repo_name,
            github_owner=github_owner,
            github_repo=github_repo,
            pr_number=pr_number,
            title=title,
            status=status.value,
            author_login=author_login,
            head_branch=head_branch,
            base_branch=base_branch,
            head_sha=head_sha,
            github_url=github_url,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_pr_reviews_repo_pr",
            set_={
                "title": stmt.excluded.title,
                "status": stmt.excluded.status,
                "author_login": stmt.excluded.author_login,
                "head_branch": stmt.excluded.head_branch,
                "base_branch": stmt.excluded.base_branch,
                "head_sha": stmt.excluded.head_sha,
                "github_url": stmt.excluded.github_url,
            },
        ).returning(PrReview)
        result = await self.session.execute(stmt)
        return result.scalar_one()

    async def get_pr(self, pr_review_id: int) -> PrReview | None:
        return await self.session.get(PrReview, pr_review_id)

    async def get_pr_by_repo(self, repo_name: str, pr_number: int) -> PrReview | None:
        stmt = select(PrReview).where(
            PrReview.repo_name == repo_name,
            PrReview.pr_number == pr_number,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_prs(
        self,
        *,
        status: PRReviewStatus | None = None,
        repo_name: str | None = None,
        author_login: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PrReview]:
        stmt = select(PrReview).order_by(PrReview.updated_at.desc()).limit(limit).offset(offset)
        if status:
            stmt = stmt.where(PrReview.status == status.value)
        if repo_name:
            stmt = stmt.where(PrReview.repo_name == repo_name)
        if author_login:
            stmt = stmt.where(PrReview.author_login == author_login)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def search_prs(self, query: str, limit: int = 10) -> list[PrReview]:
        """Search PRs by title or number."""
        stmt = select(PrReview).order_by(PrReview.updated_at.desc()).limit(limit)
        # Try numeric search (PR number)
        if query.lstrip("#").isdigit():
            pr_num = int(query.lstrip("#"))
            stmt = stmt.where(PrReview.pr_number == pr_num)
        else:
            stmt = stmt.where(PrReview.title.ilike(f"%{query}%"))
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    # ── PrReviewIteration CRUD ─────────────────────────────────────────

    async def create_iteration(
        self,
        pr_review_id: int,
        conversation_id: int,
        source: PRReviewIterationSource,
        *,
        triggered_by_user_id: int | None = None,
        head_sha: str | None = None,
    ) -> PrReviewIteration:
        iteration = PrReviewIteration(
            pr_review_id=pr_review_id,
            conversation_id=conversation_id,
            source=source,
            triggered_by_user_id=triggered_by_user_id,
            head_sha=head_sha,
            status=PRReviewIterationStatus.PENDING,
        )
        self.session.add(iteration)
        await self.session.flush()
        return iteration

    async def get_iteration(self, iteration_id: int) -> PrReviewIteration | None:
        return await self.session.get(PrReviewIteration, iteration_id)

    async def list_iterations(self, pr_review_id: int) -> list[PrReviewIteration]:
        stmt = (
            select(PrReviewIteration)
            .where(PrReviewIteration.pr_review_id == pr_review_id)
            .order_by(PrReviewIteration.created_at.desc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def update_iteration_status(
        self,
        iteration_id: int,
        status: PRReviewIterationStatus,
        *,
        summary: str | None = None,
        comment_count: int | None = None,
        cost_usd: float | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        values: dict = {"status": status.value}
        if summary is not None:
            values["summary"] = summary
        if comment_count is not None:
            values["comment_count"] = comment_count
        if cost_usd is not None:
            values["cost_usd"] = cost_usd
        if input_tokens is not None:
            values["input_tokens"] = input_tokens
        if output_tokens is not None:
            values["output_tokens"] = output_tokens
        stmt = update(PrReviewIteration).where(PrReviewIteration.id == iteration_id).values(**values)
        await self.session.execute(stmt)
        await self.session.flush()

    # ── PrUserView CRUD ────────────────────────────────────────────────

    async def record_view(self, user_id: int, pr_review_id: int) -> None:
        """Upsert a user view record (for 'Recently viewed')."""
        stmt = pg_insert(PrUserView).values(
            user_id=user_id,
            pr_review_id=pr_review_id,
            last_viewed_at=func.now(),
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_pr_user_views_user_pr",
            set_={"last_viewed_at": func.now()},
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def get_recently_viewed(self, user_id: int, limit: int = 5) -> list[PrReview]:
        stmt = (
            select(PrReview)
            .join(PrUserView, PrUserView.pr_review_id == PrReview.id)
            .where(PrUserView.user_id == user_id)
            .order_by(PrUserView.last_viewed_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    # ── My PRs (authored) ──────────────────────────────────────────────

    async def get_my_prs(self, author_login: str, limit: int = 5) -> list[PrReview]:
        stmt = (
            select(PrReview)
            .where(PrReview.author_login == author_login, PrReview.status == PRReviewStatus.OPEN.value)
            .order_by(PrReview.updated_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    # ── PrFixRequest CRUD ──────────────────────────────────────────────

    async def create_fix_request(
        self,
        pr_review_id: int,
        conversation_id: int,
        github_comment_id: int,
        *,
        iteration_id: int | None = None,
        steering_input: str | None = None,
        triggered_by_user_id: int | None = None,
    ) -> PrFixRequest:
        fix = PrFixRequest(
            pr_review_id=pr_review_id,
            conversation_id=conversation_id,
            github_comment_id=github_comment_id,
            iteration_id=iteration_id,
            steering_input=steering_input,
            triggered_by_user_id=triggered_by_user_id,
        )
        self.session.add(fix)
        await self.session.flush()
        return fix

    async def update_fix_status(
        self,
        fix_id: int,
        status: PRFixRequestStatus,
        *,
        commit_sha: str | None = None,
    ) -> None:
        values: dict = {"status": status.value}
        if commit_sha is not None:
            values["commit_sha"] = commit_sha
        stmt = update(PrFixRequest).where(PrFixRequest.id == fix_id).values(**values)
        await self.session.execute(stmt)
        await self.session.flush()
