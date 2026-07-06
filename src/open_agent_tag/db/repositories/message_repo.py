"""Message repository — CRUD for flat messages (no parts table)."""

from __future__ import annotations

import json

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.db.models.enums import MessageRole, MessageType
from open_agent_tag.db.models.message import Message


class MessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_message(
        self,
        conversation_id: int,
        role: MessageRole,
        sequence: int,
        msg_type: MessageType,
        user_id: int,
        text: str | None = None,
        call_id: str | None = None,
        metadata: dict | None = None,
        branch_id: int | None = None,
    ) -> Message:
        msg = Message(
            conversation_id=conversation_id,
            role=role,
            sequence=sequence,
            type=msg_type,
            user_id=user_id,
            text=text,
            call_id=call_id,
            metadata_=metadata,
            branch_id=branch_id,
        )
        self.session.add(msg)
        await self.session.flush()
        return msg

    async def update_tool_message(
        self,
        conversation_id: int,
        call_id: str,
        data_update: dict,
        branch_id: int | None = None,
    ) -> Message | None:
        """Find a tool message by call_id, merge data_update into its JSON text."""
        stmt = select(Message).where(
            Message.conversation_id == conversation_id,
            Message.type == MessageType.TOOL,
            Message.call_id == call_id,
        )
        if branch_id is not None:
            stmt = stmt.where(Message.branch_id == branch_id)
        else:
            stmt = stmt.where(Message.branch_id.is_(None))
        result = await self.session.execute(stmt)
        msg = result.scalar_one_or_none()
        if msg is None:
            return None
        existing = json.loads(msg.text) if msg.text else {}
        merged = {**existing, **data_update}
        msg.text = json.dumps(merged)
        await self.session.flush()
        return msg

    async def get_conversation_history(
        self,
        conversation_id: int,
        limit: int = 50,
        before_sequence: int | None = None,
        branch_id: int | None = None,
    ) -> list[Message]:
        """Return messages, cursor-paginated by sequence.

        Fetches the *latest* `limit` messages (ordered DESC) then returns
        them in ascending order so the UI renders oldest→newest.
        """
        stmt = select(Message).where(Message.conversation_id == conversation_id)
        if branch_id is not None:
            stmt = stmt.where(Message.branch_id == branch_id)
        if before_sequence is not None:
            stmt = stmt.where(Message.sequence < before_sequence)
        stmt = stmt.order_by(Message.sequence.desc()).limit(limit)

        result = await self.session.execute(stmt)
        rows = list(result.scalars().all())
        rows.reverse()
        return rows

    async def get_next_sequence(
        self, conversation_id: int, branch_id: int | None = None
    ) -> int:
        """Return ``MAX(sequence) + 1``, scoped to (conversation_id, branch_id)."""
        stmt = select(func.max(Message.sequence)).where(
            Message.conversation_id == conversation_id
        )
        if branch_id is not None:
            stmt = stmt.where(Message.branch_id == branch_id)
        else:
            stmt = stmt.where(Message.branch_id.is_(None))
        result = await self.session.execute(stmt)
        max_seq = result.scalar_one_or_none()
        return (max_seq or 0) + 1

    async def get_messages_up_to_seq(
        self,
        conversation_id: int,
        max_seq: int,
        branch_id: int | None = None,
    ) -> list[Message]:
        """Load messages up to a given sequence, optionally on a specific branch."""
        stmt = select(Message).where(
            Message.conversation_id == conversation_id,
            Message.sequence <= max_seq,
        )
        if branch_id is not None:
            stmt = stmt.where(Message.branch_id == branch_id)
        else:
            stmt = stmt.where(Message.branch_id.is_(None))
        stmt = stmt.order_by(Message.sequence)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_branch_aware_history(
        self,
        conversation_id: int,
        active_branches: dict[int, int | None],
        limit: int = 50,
    ) -> list[Message]:
        """Return the active conversation view, stitching main-branch and
        active-branch messages together.

        For each branch point with an active (non-null) branch:
          - Main-branch messages at that sequence are excluded (replaced).
          - The active branch's messages are included and positioned at
            the branch point's sequence in the final ordering.

        Messages are returned in ascending logical order, limited to the
        latest ``limit`` entries.
        """
        # Determine which sequences are replaced and which branches are active
        replaced_seqs: set[int] = set()
        active_branch_ids: list[int] = []
        branch_point_for_branch: dict[int, int] = {}  # branch_id → branch_point_seq

        for seq, branch_id in active_branches.items():
            if branch_id is not None:
                replaced_seqs.add(seq)
                active_branch_ids.append(branch_id)
                branch_point_for_branch[branch_id] = seq

        if not active_branch_ids:
            # All active branches are original — show main branch only
            stmt = (
                select(Message)
                .where(
                    Message.conversation_id == conversation_id,
                    Message.branch_id.is_(None),
                )
                .order_by(Message.sequence.desc())
                .limit(limit)
            )
            result = await self.session.execute(stmt)
            rows = list(result.scalars().all())
            rows.reverse()
            return rows

        min_bp_seq = min(replaced_seqs)

        # Main-branch messages: keep if sequence <= earliest branch point
        # OR sequence is itself a branch point (user message that spawned a branch).
        # Everything else on the main branch is replaced by branch content.
        main_cond = and_(
            Message.branch_id.is_(None),
            or_(
                Message.sequence <= min_bp_seq,
                Message.sequence.in_(replaced_seqs),
            ),
        )

        # Active branch messages
        branch_cond = Message.branch_id.in_(active_branch_ids)

        stmt = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .where(or_(main_cond, branch_cond))
        )

        result = await self.session.execute(stmt)
        all_msgs = list(result.scalars().all())

        # Sort by effective sequence:
        #   - Main-branch messages use their own sequence
        #   - Branch messages map to: branch_point_seq + branch_seq
        #     so branch seq 1 sits right after the user msg at branch_point_seq
        # Tie-break: branch messages sort after main messages at same effective seq
        def sort_key(m: Message) -> tuple[int, int]:
            if m.branch_id is None:
                return (m.sequence, 0)
            bp = branch_point_for_branch.get(m.branch_id, 0)
            return (bp + m.sequence, 1)

        all_msgs.sort(key=sort_key)

        # Return the latest `limit` messages
        return all_msgs[-limit:] if len(all_msgs) > limit else all_msgs

    async def update_message_metadata(self, message_id: int, metadata: dict) -> Message:
        msg = await self.session.get(Message, message_id)
        if msg is None:
            raise ValueError(f"Message {message_id} not found")
        msg.metadata_ = metadata
        await self.session.flush()
        return msg
