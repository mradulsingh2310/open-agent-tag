"""Conversation repository — CRUD + access control for conversations."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.db.models.conversation import Conversation
from open_agent_tag.db.models.conversation_access import ConversationAccess
from open_agent_tag.db.models.enums import AccessRole, ConversationSource, ConversationStatus


class ConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        owner_id: int,
        source: ConversationSource,
        title: str | None = None,
        slack_channel_id: str | None = None,
        slack_thread_ts: str | None = None,
    ) -> Conversation:
        conv = Conversation(
            owner_id=owner_id,
            source=source,
            title=title,
            slack_channel_id=slack_channel_id,
            slack_thread_ts=slack_thread_ts,
        )
        self.session.add(conv)
        await self.session.flush()

        # Auto-create owner access row
        access = ConversationAccess(
            user_id=owner_id,
            conversation_id=conv.id,
            role=AccessRole.OWNER,
        )
        self.session.add(access)
        await self.session.flush()

        return conv

    async def get_by_id(self, conversation_id: int) -> Conversation | None:
        return await self.session.get(Conversation, conversation_id)

    async def list_for_user(
        self,
        user_id: int,
        limit: int = 50,
        *,
        cursor_updated_at: datetime | None = None,
        cursor_id: int | None = None,
    ) -> list[Conversation]:
        """List conversations the user has access to, ordered by updated_at DESC.

        Cursor-based pagination using composite (updated_at, id):
        - Pass both cursor_updated_at and cursor_id for the next page.
        - Omit both for the first page.

        Uses the n+1 trick: caller should request limit+1 to determine has_more.
        """
        stmt = (
            select(Conversation)
            .join(
                ConversationAccess,
                ConversationAccess.conversation_id == Conversation.id,
            )
            .where(ConversationAccess.user_id == user_id)
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
            .limit(limit)
        )

        if cursor_updated_at is not None and cursor_id is not None:
            # Fetch rows that come AFTER the cursor in DESC order:
            # (updated_at, id) < (cursor_updated_at, cursor_id)
            stmt = stmt.where(
                tuple_(Conversation.updated_at, Conversation.id)
                < tuple_(cursor_updated_at, cursor_id)
            )

        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def update_title(self, conversation_id: int, title: str) -> Conversation:
        conv = await self.get_by_id(conversation_id)
        if conv is None:
            raise ValueError(f"Conversation {conversation_id} not found")
        conv.title = title
        await self.session.flush()
        return conv

    async def update_status(self, conversation_id: int, status: ConversationStatus) -> Conversation:
        conv = await self.get_by_id(conversation_id)
        if conv is None:
            raise ValueError(f"Conversation {conversation_id} not found")
        conv.status = status
        await self.session.flush()
        return conv

    async def delete(self, conversation_id: int) -> None:
        conv = await self.get_by_id(conversation_id)
        if conv is None:
            raise ValueError(f"Conversation {conversation_id} not found")
        await self.session.delete(conv)
        await self.session.flush()

    async def get_by_slack_thread(
        self, slack_channel_id: str, slack_thread_ts: str
    ) -> Conversation | None:
        stmt = select(Conversation).where(
            Conversation.slack_channel_id == slack_channel_id,
            Conversation.slack_thread_ts == slack_thread_ts,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def add_participant(
        self,
        conversation_id: int,
        user_id: int,
        role: AccessRole = AccessRole.PARTICIPANT,
    ) -> ConversationAccess:
        access = ConversationAccess(
            user_id=user_id,
            conversation_id=conversation_id,
            role=role,
        )
        self.session.add(access)
        await self.session.flush()
        return access

    async def remove_participant(self, conversation_id: int, user_id: int) -> None:
        stmt = delete(ConversationAccess).where(
            ConversationAccess.conversation_id == conversation_id,
            ConversationAccess.user_id == user_id,
            ConversationAccess.role != AccessRole.OWNER,  # never remove owner
        )
        await self.session.execute(stmt)
        await self.session.flush()

    async def check_access(self, conversation_id: int, user_id: int) -> AccessRole | None:
        stmt = select(ConversationAccess.role).where(
            ConversationAccess.conversation_id == conversation_id,
            ConversationAccess.user_id == user_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()
