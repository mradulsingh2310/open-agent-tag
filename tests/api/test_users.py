"""Tests for user API endpoints."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from tests.api.conftest import auth_headers


class TestGetMe:
    """GET /api/v1/users/me"""

    async def test_creates_user_on_first_call(self, client: AsyncClient):
        resp = await client.get("/api/v1/users/me", headers=auth_headers("new@example.com"))
        assert resp.status_code == 200
        data = resp.json()
        assert data["email"] == "new@example.com"
        assert data["display_name"] is None
        assert "id" in data
        assert "created_at" in data

    async def test_returns_existing_user_on_second_call(self, client: AsyncClient):
        headers = auth_headers("repeat@example.com")
        resp1 = await client.get("/api/v1/users/me", headers=headers)
        resp2 = await client.get("/api/v1/users/me", headers=headers)
        assert resp1.json()["id"] == resp2.json()["id"]

    async def test_401_without_header(self, client: AsyncClient):
        resp = await client.get("/api/v1/users/me")
        assert resp.status_code == 401

    async def test_401_with_empty_header(self, client: AsyncClient):
        resp = await client.get("/api/v1/users/me", headers={"X-User-Email": ""})
        assert resp.status_code == 401

    async def test_email_is_lowercased(self, client: AsyncClient):
        resp = await client.get("/api/v1/users/me", headers=auth_headers("UPPER@Example.COM"))
        assert resp.json()["email"] == "upper@example.com"


class TestPatchMe:
    """PATCH /api/v1/users/me"""

    async def test_set_display_name(self, client: AsyncClient):
        headers = auth_headers("onboard@example.com")
        # First call creates user with NULL display_name
        resp = await client.get("/api/v1/users/me", headers=headers)
        assert resp.json()["display_name"] is None

        # PATCH to set display_name
        resp = await client.patch(
            "/api/v1/users/me",
            headers=headers,
            json={"display_name": "Alice"},
        )
        assert resp.status_code == 200
        assert resp.json()["display_name"] == "Alice"

    async def test_update_display_name(self, client: AsyncClient):
        headers = auth_headers("rename@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        await client.patch("/api/v1/users/me", headers=headers, json={"display_name": "Bob"})
        resp = await client.patch(
            "/api/v1/users/me", headers=headers, json={"display_name": "Charlie"}
        )
        assert resp.json()["display_name"] == "Charlie"

    async def test_display_name_required(self, client: AsyncClient):
        headers = auth_headers("noname@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        resp = await client.patch("/api/v1/users/me", headers=headers, json={})
        assert resp.status_code == 422

    async def test_display_name_not_empty(self, client: AsyncClient):
        headers = auth_headers("empty@example.com")
        await client.get("/api/v1/users/me", headers=headers)

        resp = await client.patch("/api/v1/users/me", headers=headers, json={"display_name": ""})
        assert resp.status_code == 422
