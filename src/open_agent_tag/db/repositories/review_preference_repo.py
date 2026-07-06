"""Review preference repository — CRUD + dispute resolution for team review preferences."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.db.models.review_preference import ReviewPreference


class ReviewPreferenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_active_preferences(self, repo: str) -> list[ReviewPreference]:
        """Get all active + disputed preferences for a repo."""
        stmt = (
            select(ReviewPreference)
            .where(ReviewPreference.repo == repo)
            .where(ReviewPreference.status.in_(["active", "disputed"]))
            .order_by(ReviewPreference.created_at.desc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def add_preference(
        self,
        repo: str,
        pattern: str,
        action: str,
        reason: str,
        source_author: str,
        source_pr: int,
    ) -> ReviewPreference:
        """Add a new review preference."""
        pref = ReviewPreference(
            repo=repo,
            pattern=pattern,
            action=action,
            reason=reason,
            source_author=source_author,
            source_pr=source_pr,
            source_date=datetime.now(timezone.utc),
            status="active",
        )
        self.session.add(pref)
        await self.session.flush()
        return pref

    async def find_conflicting(
        self, repo: str, pattern: str
    ) -> list[ReviewPreference]:
        """Find existing preferences that match a pattern (for conflict detection)."""
        stmt = (
            select(ReviewPreference)
            .where(ReviewPreference.repo == repo)
            .where(ReviewPreference.status == "active")
            .where(ReviewPreference.pattern.ilike(f"%{pattern}%"))
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def dispute_preference(
        self,
        preference_id: int,
        disputed_by: str,
        reason: str,
    ) -> None:
        """Mark a preference as disputed."""
        stmt = (
            update(ReviewPreference)
            .where(ReviewPreference.id == preference_id)
            .values(
                status="disputed",
                disputed_by=disputed_by,
                disputed_reason=reason,
            )
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def resolve_dispute(
        self, preference_id: int, winning_action: str
    ) -> None:
        """Resolve a dispute — set the winning action and reactivate."""
        stmt = (
            update(ReviewPreference)
            .where(ReviewPreference.id == preference_id)
            .values(
                status="active",
                action=winning_action,
                disputed_by=None,
                disputed_reason=None,
            )
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def mark_stale(self, cutoff_date: datetime) -> int:
        """Mark preferences older than cutoff as stale. Returns count updated."""
        stmt = (
            update(ReviewPreference)
            .where(ReviewPreference.status == "active")
            .where(ReviewPreference.source_date < cutoff_date)
            .values(status="stale")
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.rowcount  # type: ignore[return-value]
