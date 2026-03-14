"""Message & Part repository — CRUD for messages and their content parts."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from strike.db.models.enums import MessageRole, PartType
from strike.db.models.message import Message
from strike.db.models.part import Part


class MessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_message(
        self,
        conversation_id: int,
        role: MessageRole,
        sequence: int,
        user_id: int | None = None,
        metadata: dict | None = None,
    ) -> Message:
        msg = Message(
            conversation_id=conversation_id,
            role=role,
            sequence=sequence,
            user_id=user_id,
            metadata_=metadata,
        )
        self.session.add(msg)
        await self.session.flush()
        return msg

    async def add_part(
        self,
        message_id: int,
        conversation_id: int,
        sequence: int,
        part_type: PartType,
        data: dict,
    ) -> Part:
        part = Part(
            message_id=message_id,
            conversation_id=conversation_id,
            sequence=sequence,
            type=part_type,
            data=data,
        )
        self.session.add(part)
        await self.session.flush()
        return part

    async def update_part(self, part_id: int, data: dict) -> Part:
        part = await self.session.get(Part, part_id)
        if part is None:
            raise ValueError(f"Part {part_id} not found")
        part.data = data
        await self.session.flush()
        return part

    async def update_part_by_call_id(
        self, conversation_id: int, call_id: str, data_update: dict
    ) -> Part | None:
        """Find a tool part by its ``data->call_id`` and merge *data_update* into its data."""
        stmt = select(Part).where(
            Part.conversation_id == conversation_id,
            Part.type == PartType.TOOL,
            Part.data["call_id"].astext == call_id,
        )
        result = await self.session.execute(stmt)
        part = result.scalar_one_or_none()
        if part is None:
            return None
        merged = {**part.data, **data_update}
        part.data = merged
        await self.session.flush()
        return part

    async def get_conversation_history(
        self,
        conversation_id: int,
        limit: int = 50,
        before_sequence: int | None = None,
    ) -> list[Message]:
        """Return messages with nested parts, cursor-paginated by sequence."""
        stmt = (
            select(Message)
            .options(selectinload(Message.parts))
            .where(Message.conversation_id == conversation_id)
        )
        if before_sequence is not None:
            stmt = stmt.where(Message.sequence < before_sequence)
        stmt = stmt.order_by(Message.sequence.asc()).limit(limit)

        result = await self.session.execute(stmt)
        return list(result.scalars().unique().all())

    async def get_next_sequence(self, conversation_id: int) -> int:
        """Return ``MAX(sequence) + 1``, or ``1`` if no messages exist."""
        stmt = select(func.max(Message.sequence)).where(Message.conversation_id == conversation_id)
        result = await self.session.execute(stmt)
        max_seq = result.scalar_one_or_none()
        return (max_seq or 0) + 1

    async def update_message_metadata(self, message_id: int, metadata: dict) -> Message:
        msg = await self.session.get(Message, message_id)
        if msg is None:
            raise ValueError(f"Message {message_id} not found")
        msg.metadata_ = metadata
        await self.session.flush()
        return msg
