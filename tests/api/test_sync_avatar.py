"""Tests for POST /api/v1/users/me/sync-avatar endpoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import AsyncClient

from tests.api.conftest import auth_headers


def _mock_async_client(responses: list[httpx.Response]):
    """Create a mock that replaces httpx.AsyncClient as an async context manager."""
    transport = httpx.MockTransport(lambda req: responses.pop(0))
    real_client = httpx.AsyncClient(transport=transport)

    @asynccontextmanager
    async def fake_client(*args, **kwargs):
        yield real_client

    return fake_client


class TestSyncAvatar:
    """POST /api/v1/users/me/sync-avatar"""

    @pytest.fixture(autouse=True)
    def _set_env(self, monkeypatch):
        monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test-token")
        monkeypatch.setenv("UPLOADCARE_PUBLIC_KEY", "test-uc-pub-key")
        monkeypatch.setenv("UPLOADCARE_SECRET_KEY", "test-uc-secret-key")

    async def test_no_slack_id_looks_up_by_email_and_syncs(self, client: AsyncClient):
        """User without slack_user_id — should lookup by email, link, and sync avatar."""
        headers = auth_headers("avatar-lookup@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        responses = [
            # 1. users.lookupByEmail → found
            httpx.Response(200, json={"ok": True, "user": {"id": "U_FOUND_123"}}),
            # 2. users.info → profile with image
            httpx.Response(200, json={
                "ok": True,
                "user": {"profile": {"image_512": "https://slack.com/avatar.jpg"}},
            }),
            # 3. Download image
            httpx.Response(200, content=b"fake-image-bytes", headers={"content-type": "image/jpeg"}),
            # 4. Upload to UploadCare
            httpx.Response(200, json={"file": "uc-uuid-abc123"}),
        ]

        with patch("open_agent_tag.api.routes.users.httpx.AsyncClient", side_effect=_mock_async_client(responses)):
            resp = await client.post("/api/v1/users/me/sync-avatar", headers=headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["avatar_sync_status"] == "synced"
        assert data["slack_user_id"] == "U_FOUND_123"
        assert data["avatar_url"] is not None

    async def test_no_slack_id_email_not_found_returns_not_found(self, client: AsyncClient):
        """User without slack_user_id and email not in Slack → returns 200 with not_found."""
        headers = auth_headers("no-slack@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        responses = [
            httpx.Response(200, json={"ok": False, "error": "users_not_found"}),
        ]

        with patch("open_agent_tag.api.routes.users.httpx.AsyncClient", side_effect=_mock_async_client(responses)):
            resp = await client.post("/api/v1/users/me/sync-avatar", headers=headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["avatar_sync_status"] == "not_found"
        assert data["avatar_url"] is None

    async def test_no_slack_id_email_not_found_persists_status(self, client: AsyncClient):
        """After NOT_FOUND is set, GET /me should reflect the persisted status."""
        headers = auth_headers("persist-check@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        responses = [
            httpx.Response(200, json={"ok": False, "error": "users_not_found"}),
        ]

        with patch("open_agent_tag.api.routes.users.httpx.AsyncClient", side_effect=_mock_async_client(responses)):
            await client.post("/api/v1/users/me/sync-avatar", headers=headers)

        # GET /me should show not_found (proving the status was persisted, not rolled back)
        resp = await client.get("/api/v1/users/me", headers=headers)
        assert resp.json()["avatar_sync_status"] == "not_found"

    async def test_with_slack_id_syncs_directly(self, client: AsyncClient, db_session):
        """User with existing slack_user_id — skips lookup, syncs directly."""
        from open_agent_tag.db.repositories.user_repo import UserRepository

        headers = auth_headers("has-slack@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        repo = UserRepository(db_session)
        user = await repo.get_by_email("has-slack@example.com")
        user.slack_user_id = "U_EXISTING_456"
        await db_session.flush()

        responses = [
            # users.info (no lookupByEmail needed)
            httpx.Response(200, json={
                "ok": True,
                "user": {"profile": {"image_512": "https://slack.com/img.jpg"}},
            }),
            # Download image
            httpx.Response(200, content=b"img-data", headers={"content-type": "image/jpeg"}),
            # Upload to UploadCare
            httpx.Response(200, json={"file": "uc-uuid-def456"}),
        ]

        with patch("open_agent_tag.api.routes.users.httpx.AsyncClient", side_effect=_mock_async_client(responses)):
            resp = await client.post("/api/v1/users/me/sync-avatar", headers=headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["avatar_sync_status"] == "synced"
        assert data["avatar_url"] is not None

    async def test_missing_slack_token_returns_500(self, client: AsyncClient, monkeypatch):
        monkeypatch.delenv("SLACK_BOT_TOKEN")
        headers = auth_headers("no-token@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        resp = await client.post("/api/v1/users/me/sync-avatar", headers=headers)
        assert resp.status_code == 500

    async def test_missing_uploadcare_key_returns_500(self, client: AsyncClient, monkeypatch):
        monkeypatch.delenv("UPLOADCARE_PUBLIC_KEY")
        headers = auth_headers("no-uc@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        resp = await client.post("/api/v1/users/me/sync-avatar", headers=headers)
        assert resp.status_code == 500

    async def test_no_profile_image_returns_not_found(self, client: AsyncClient, db_session):
        """Slack profile has no image → returns 200 with not_found status."""
        from open_agent_tag.db.repositories.user_repo import UserRepository

        headers = auth_headers("no-photo@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        repo = UserRepository(db_session)
        user = await repo.get_by_email("no-photo@example.com")
        user.slack_user_id = "U_NOPHOTO"
        await db_session.flush()

        responses = [
            httpx.Response(200, json={"ok": True, "user": {"profile": {}}}),
        ]

        with patch("open_agent_tag.api.routes.users.httpx.AsyncClient", side_effect=_mock_async_client(responses)):
            resp = await client.post("/api/v1/users/me/sync-avatar", headers=headers)

        assert resp.status_code == 200
        assert resp.json()["avatar_sync_status"] == "not_found"
