"""Branch repository — CRUD for message branches and active branch tracking."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.db.models.active_branch import ConversationActiveBranch
from open_agent_tag.db.models.message_branch import MessageBranch


class BranchRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_branch(
        self,
        conversation_id: int,
        parent_branch_id: int | None,
        branch_point_seq: int,
        retry_mode: str | None = None,
        instruction: str | None = None,
    ) -> MessageBranch:
        # Auto-assign branch_index = count of existing branches at same point
        stmt = select(func.count()).where(
            MessageBranch.conversation_id == conversation_id,
            MessageBranch.branch_point_seq == branch_point_seq,
        )
        result = await self.session.execute(stmt)
        count = result.scalar_one()
        # +1 because index 0 is reserved for the original/main branch (implicit)
        branch_index = count + 1

        branch = MessageBranch(
            conversation_id=conversation_id,
            parent_branch_id=parent_branch_id,
            branch_point_seq=branch_point_seq,
            branch_index=branch_index,
            retry_mode=retry_mode,
            retry_instruction=instruction,
        )
        self.session.add(branch)
        await self.session.flush()
        return branch

    async def get_branches_at_point(
        self, conversation_id: int, branch_point_seq: int
    ) -> list[MessageBranch]:
        stmt = (
            select(MessageBranch)
            .where(
                MessageBranch.conversation_id == conversation_id,
                MessageBranch.branch_point_seq == branch_point_seq,
            )
            .order_by(MessageBranch.branch_index)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_all_branch_points(
        self, conversation_id: int
    ) -> dict[int, list[MessageBranch]]:
        """Return all branches grouped by branch_point_seq."""
        stmt = (
            select(MessageBranch)
            .where(MessageBranch.conversation_id == conversation_id)
            .order_by(MessageBranch.branch_point_seq, MessageBranch.branch_index)
        )
        result = await self.session.execute(stmt)
        branches = list(result.scalars().all())

        grouped: dict[int, list[MessageBranch]] = {}
        for b in branches:
            grouped.setdefault(b.branch_point_seq, []).append(b)
        return grouped

    async def set_active_branch(
        self,
        conversation_id: int,
        branch_point_seq: int,
        branch_id: int | None,
    ) -> None:
        """Upsert the active branch for a given branch point."""
        from open_agent_tag.db.models.base import snowflake_gen

        stmt = pg_insert(ConversationActiveBranch).values(
            id=next(snowflake_gen),
            conversation_id=conversation_id,
            branch_point_seq=branch_point_seq,
            active_branch_id=branch_id,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_conversation_active_branches_conv_seq",
            set_={"active_branch_id": branch_id},
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def get_active_branches(
        self, conversation_id: int
    ) -> dict[int, int | None]:
        """Return mapping of branch_point_seq → active_branch_id."""
        stmt = select(ConversationActiveBranch).where(
            ConversationActiveBranch.conversation_id == conversation_id
        )
        result = await self.session.execute(stmt)
        rows = result.scalars().all()
        return {r.branch_point_seq: r.active_branch_id for r in rows}

    async def update_sdk_session_id(
        self, branch_id: int, sdk_session_id: str
    ) -> None:
        branch = await self.session.get(MessageBranch, branch_id)
        if branch:
            branch.sdk_session_id = sdk_session_id
            await self.session.flush()

    async def get_branch(self, branch_id: int) -> MessageBranch | None:
        return await self.session.get(MessageBranch, branch_id)
