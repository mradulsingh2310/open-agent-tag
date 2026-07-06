"""Tests for conversation API endpoints."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from tests.api.conftest import auth_headers


class TestCreateConversation:
    """POST /api/v1/conversations"""

    async def test_create_web_conversation(self, client: AsyncClient):
        headers = auth_headers("creator@example.com")
        resp = await client.post(
            "/api/v1/conversations",
            headers=headers,
            json={"source": "web"},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["source"] == "web"
        assert data["status"] == "active"
        assert data["title"] is None
        assert "id" in data
        assert "owner_id" in data

    async def test_create_defaults_to_web(self, client: AsyncClient):
        headers = auth_headers("default@example.com")
        resp = await client.post(
            "/api/v1/conversations",
            headers=headers,
            json={},
        )
        assert resp.status_code == 201
        assert resp.json()["source"] == "web"

    async def test_create_desktop_conversation(self, client: AsyncClient):
        headers = auth_headers("desktop@example.com")
        resp = await client.post(
            "/api/v1/conversations",
            headers=headers,
            json={"source": "desktop"},
        )
        assert resp.status_code == 201
        assert resp.json()["source"] == "desktop"


class TestListConversations:
    """GET /api/v1/conversations"""

    async def test_list_empty(self, client: AsyncClient):
        headers = auth_headers("empty-list@example.com")
        resp = await client.get("/api/v1/conversations", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["data"] == []
        assert data["has_more"] is False
        assert data["next_cursor"] is None

    async def test_list_own_conversations(self, client: AsyncClient):
        headers = auth_headers("lister@example.com")
        # Create 3 conversations
        for _ in range(3):
            await client.post("/api/v1/conversations", headers=headers, json={})

        resp = await client.get("/api/v1/conversations", headers=headers)
        data = resp.json()
        assert len(data["data"]) == 3
        assert data["has_more"] is False

    async def test_does_not_see_others_conversations(self, client: AsyncClient):
        # User A creates conversations
        await client.post(
            "/api/v1/conversations",
            headers=auth_headers("userA@example.com"),
            json={},
        )

        # User B should not see them
        resp = await client.get(
            "/api/v1/conversations",
            headers=auth_headers("userB@example.com"),
        )
        assert len(resp.json()["data"]) == 0

    async def test_cursor_pagination(self, client: AsyncClient):
        headers = auth_headers("paginator@example.com")
        # Create 5 conversations
        for _ in range(5):
            await client.post("/api/v1/conversations", headers=headers, json={})

        # First page: limit=2
        resp = await client.get("/api/v1/conversations?limit=2", headers=headers)
        data = resp.json()
        assert len(data["data"]) == 2
        assert data["has_more"] is True
        assert data["next_cursor"] is not None

        # Second page
        resp = await client.get(
            f"/api/v1/conversations?limit=2&cursor={data['next_cursor']}",
            headers=headers,
        )
        data2 = resp.json()
        assert len(data2["data"]) == 2
        assert data2["has_more"] is True

        # Third page
        resp = await client.get(
            f"/api/v1/conversations?limit=2&cursor={data2['next_cursor']}",
            headers=headers,
        )
        data3 = resp.json()
        assert len(data3["data"]) == 1
        assert data3["has_more"] is False

        # No overlap between pages
        all_ids = [c["id"] for c in data["data"] + data2["data"] + data3["data"]]
        assert len(all_ids) == len(set(all_ids))

    async def test_invalid_cursor_returns_400(self, client: AsyncClient):
        headers = auth_headers("bad-cursor@example.com")
        resp = await client.get("/api/v1/conversations?cursor=invalid", headers=headers)
        assert resp.status_code == 400

    async def test_ordered_by_updated_at_desc(self, client: AsyncClient):
        headers = auth_headers("orderer@example.com")
        for _ in range(3):
            await client.post("/api/v1/conversations", headers=headers, json={})

        resp = await client.get("/api/v1/conversations", headers=headers)
        data = resp.json()["data"]
        timestamps = [c["updated_at"] for c in data]
        assert timestamps == sorted(timestamps, reverse=True)


class TestGetConversation:
    """GET /api/v1/conversations/{id}"""

    async def test_get_own_conversation(self, client: AsyncClient):
        headers = auth_headers("getter@example.com")
        create_resp = await client.post("/api/v1/conversations", headers=headers, json={})
        conv_id = create_resp.json()["id"]

        resp = await client.get(f"/api/v1/conversations/{conv_id}", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == conv_id
        assert "messages" in data
        assert isinstance(data["messages"], list)

    async def test_404_for_nonexistent(self, client: AsyncClient):
        headers = auth_headers("ghost@example.com")
        resp = await client.get("/api/v1/conversations/999999999", headers=headers)
        assert resp.status_code == 404

    async def test_404_for_others_conversation(self, client: AsyncClient):
        # User A creates
        create_resp = await client.post(
            "/api/v1/conversations",
            headers=auth_headers("ownerA@example.com"),
            json={},
        )
        conv_id = create_resp.json()["id"]

        # User B cannot see it
        resp = await client.get(
            f"/api/v1/conversations/{conv_id}",
            headers=auth_headers("strangerB@example.com"),
        )
        assert resp.status_code == 404


class TestDeleteConversation:
    """DELETE /api/v1/conversations/{id}"""

    async def test_owner_can_delete(self, client: AsyncClient):
        headers = auth_headers("deleter@example.com")
        create_resp = await client.post("/api/v1/conversations", headers=headers, json={})
        conv_id = create_resp.json()["id"]

        resp = await client.delete(f"/api/v1/conversations/{conv_id}", headers=headers)
        assert resp.status_code == 204

        # Verify it's gone
        resp = await client.get(f"/api/v1/conversations/{conv_id}", headers=headers)
        assert resp.status_code == 404

    async def test_404_for_nonexistent(self, client: AsyncClient):
        headers = auth_headers("del-ghost@example.com")
        resp = await client.delete("/api/v1/conversations/999999999", headers=headers)
        assert resp.status_code == 404

    async def test_403_for_non_owner(self, client: AsyncClient, db_session):
        """Non-owner with access gets 403, not 404."""
        from open_agent_tag.db.models.enums import AccessRole
        from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
        from open_agent_tag.db.repositories.user_repo import UserRepository

        # Create owner + conversation via API
        owner_headers = auth_headers("del-owner@example.com")
        create_resp = await client.post("/api/v1/conversations", headers=owner_headers, json={})
        conv_id = create_resp.json()["id"]

        # Add a participant directly in DB
        user_repo = UserRepository(db_session)
        participant, _ = await user_repo.create_or_get_by_email("del-participant@example.com")
        conv_repo = ConversationRepository(db_session)
        await conv_repo.add_participant(int(conv_id), participant.id, AccessRole.PARTICIPANT)
        await db_session.flush()

        # Participant gets 403
        resp = await client.delete(
            f"/api/v1/conversations/{conv_id}",
            headers=auth_headers("del-participant@example.com"),
        )
        assert resp.status_code == 403
        assert "owner" in resp.json()["detail"].lower()
