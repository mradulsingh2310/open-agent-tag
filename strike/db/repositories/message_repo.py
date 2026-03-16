"""Message repository — CRUD for flat messages (no parts table)."""

from __future__ import annotations

import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from strike.db.models.enums import MessageRole, MessageType
from strike.db.models.message import Message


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
        )
        self.session.add(msg)
        await self.session.flush()
        return msg

    async def update_tool_message(
        self,
        conversation_id: int,
        call_id: str,
        data_update: dict,
    ) -> Message | None:
        """Find a tool message by call_id, merge data_update into its JSON text."""
        stmt = select(Message).where(
            Message.conversation_id == conversation_id,
            Message.type == MessageType.TOOL,
            Message.call_id == call_id,
        )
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
    ) -> list[Message]:
        """Return messages, cursor-paginated by sequence.

        Fetches the *latest* `limit` messages (ordered DESC) then returns
        them in ascending order so the UI renders oldest→newest.
        When `before_sequence` is provided, fetches the latest messages
        *before* that sequence number (for scrolling up / loading older).
        """
        stmt = select(Message).where(Message.conversation_id == conversation_id)
        if before_sequence is not None:
            stmt = stmt.where(Message.sequence < before_sequence)
        # DESC to grab the most recent slice, then reverse for ASC display
        stmt = stmt.order_by(Message.sequence.desc()).limit(limit)

        result = await self.session.execute(stmt)
        rows = list(result.scalars().all())
        rows.reverse()
        return rows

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
