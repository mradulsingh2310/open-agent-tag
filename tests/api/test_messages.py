"""Tests for message API endpoints."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.api.conftest import auth_headers


async def _create_conversation_with_messages(
    client: AsyncClient,
    db_session: AsyncSession,
    email: str,
    message_count: int = 5,
) -> int:
    """Helper: create a conversation and add messages directly via DB."""
    from open_agent_tag.db.models.enums import ConversationSource, MessageRole, MessageType
    from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
    from open_agent_tag.db.repositories.message_repo import MessageRepository
    from open_agent_tag.db.repositories.user_repo import UserRepository

    user_repo = UserRepository(db_session)
    user, _ = await user_repo.create_or_get_by_email(email)

    conv_repo = ConversationRepository(db_session)
    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    msg_repo = MessageRepository(db_session)
    for i in range(1, message_count + 1):
        role = MessageRole.USER if i % 2 == 1 else MessageRole.ASSISTANT
        await msg_repo.create_message(
            conversation_id=conv.id,
            role=role,
            sequence=i,
            msg_type=MessageType.TEXT,
            user_id=user.id,
            text=f"Message {i}",
        )

    await db_session.flush()
    return conv.id


class TestListMessages:
    """GET /api/v1/conversations/{id}/messages"""

    async def test_list_messages(self, client: AsyncClient, db_session: AsyncSession):
        conv_id = await _create_conversation_with_messages(
            client, db_session, "msg-list@example.com", message_count=3
        )
        headers = auth_headers("msg-list@example.com")

        resp = await client.get(f"/api/v1/conversations/{conv_id}/messages", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["data"]) == 3
        assert data["has_more"] is False

    async def test_messages_ordered_by_sequence_asc(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        conv_id = await _create_conversation_with_messages(
            client, db_session, "msg-order@example.com", message_count=5
        )
        headers = auth_headers("msg-order@example.com")

        resp = await client.get(f"/api/v1/conversations/{conv_id}/messages", headers=headers)
        data = resp.json()["data"]
        sequences = [m["sequence"] for m in data]
        assert sequences == sorted(sequences)

    async def test_messages_have_type_and_text(self, client: AsyncClient, db_session: AsyncSession):
        conv_id = await _create_conversation_with_messages(
            client, db_session, "msg-flat@example.com", message_count=1
        )
        headers = auth_headers("msg-flat@example.com")

        resp = await client.get(f"/api/v1/conversations/{conv_id}/messages", headers=headers)
        msg = resp.json()["data"][0]
        assert msg["type"] == "text"
        assert msg["text"] == "Message 1"
        assert "parts" not in msg

    async def test_pagination_with_before_sequence(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        conv_id = await _create_conversation_with_messages(
            client, db_session, "msg-page@example.com", message_count=10
        )
        headers = auth_headers("msg-page@example.com")

        resp = await client.get(
            f"/api/v1/conversations/{conv_id}/messages?limit=3",
            headers=headers,
        )
        data = resp.json()
        assert len(data["data"]) == 3
        assert data["has_more"] is True

    async def test_404_for_nonexistent_conversation(self, client: AsyncClient):
        headers = auth_headers("msg-ghost@example.com")
        resp = await client.get(
            "/api/v1/conversations/999999999/messages",
            headers=headers,
        )
        assert resp.status_code == 404

    async def test_404_for_others_conversation(self, client: AsyncClient, db_session: AsyncSession):
        conv_id = await _create_conversation_with_messages(
            client, db_session, "msg-owner@example.com", message_count=1
        )
        resp = await client.get(
            f"/api/v1/conversations/{conv_id}/messages",
            headers=auth_headers("msg-stranger@example.com"),
        )
        assert resp.status_code == 404

    async def test_empty_conversation(self, client: AsyncClient):
        headers = auth_headers("msg-empty@example.com")
        create_resp = await client.post("/api/v1/conversations", headers=headers, json={})
        conv_id = create_resp.json()["id"]

        resp = await client.get(f"/api/v1/conversations/{conv_id}/messages", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["data"] == []
        assert data["has_more"] is False
