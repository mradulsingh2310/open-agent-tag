"""Tests for strike/services/team_auth.py - Team authorization service."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from strike.services.team_auth import TeamAuth, CODING_TOOLS_BLOCKED_FOR_NON_ENGINEERS


class TestCodingToolsBlockedForNonEngineers:
    """Tests for the blocked tools constant."""

    def test_is_set(self):
        assert isinstance(CODING_TOOLS_BLOCKED_FOR_NON_ENGINEERS, set)

    def test_write_blocked(self):
        assert "Write" in CODING_TOOLS_BLOCKED_FOR_NON_ENGINEERS

    def test_edit_blocked(self):
        assert "Edit" in CODING_TOOLS_BLOCKED_FOR_NON_ENGINEERS

    def test_bash_blocked(self):
        assert "Bash" in CODING_TOOLS_BLOCKED_FOR_NON_ENGINEERS


class TestTeamAuthInitialize:
    """Tests for TeamAuth initialization."""

    @pytest.mark.asyncio
    async def test_initialization_success(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(
            return_value={
                "usergroups": [
                    {
                        "id": "S123",
                        "handle": "dept-engineering",
                        "name": "dept-engineering",
                    }
                ]
            }
        )
        client.usergroups_users_list = AsyncMock(
            return_value={"users": ["U001", "U002", "U003"]}
        )

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        result = await auth.initialize()

        assert result is True
        assert auth._usergroup_id == "S123"
        assert auth._member_ids == {"U001", "U002", "U003"}
        assert auth.is_configured is True

    @pytest.mark.asyncio
    async def test_usergroup_not_found(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(return_value={"usergroups": []})

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        result = await auth.initialize()

        assert result is True
        assert auth._usergroup_id is None
        assert auth.is_configured is False

    @pytest.mark.asyncio
    async def test_api_error_returns_gracefully(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(side_effect=Exception("API error"))

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        result = await auth.initialize()

        assert result is False
        assert auth._initialized is True


class TestTeamAuthIsMember:
    """Tests for is_member method."""

    @pytest.mark.asyncio
    async def test_member_returns_true(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(
            return_value={"usergroups": [{"id": "S123", "handle": "dept-engineering"}]}
        )
        client.usergroups_users_list = AsyncMock(
            return_value={"users": ["U001", "U002"]}
        )

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        await auth.initialize()

        assert auth.is_member("U001") is True
        assert auth.is_member("U002") is True

    @pytest.mark.asyncio
    async def test_non_member_returns_false(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(
            return_value={"usergroups": [{"id": "S123", "handle": "dept-engineering"}]}
        )
        client.usergroups_users_list = AsyncMock(
            return_value={"users": ["U001", "U002"]}
        )

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        await auth.initialize()

        assert auth.is_member("U999") is False

    @pytest.mark.asyncio
    async def test_not_initialized_allows_access(self):
        client = MagicMock()
        auth = TeamAuth(client=client, usergroup_name="dept-engineering")

        assert auth.is_member("U001") is True

    @pytest.mark.asyncio
    async def test_no_usergroup_allows_access(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(return_value={"usergroups": []})

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        await auth.initialize()

        assert auth.is_member("U001") is True


class TestTeamAuthRefresh:
    """Tests for refresh method."""

    @pytest.mark.asyncio
    async def test_refresh_updates_member_list(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(
            return_value={"usergroups": [{"id": "S123", "handle": "dept-engineering"}]}
        )
        client.usergroups_users_list = AsyncMock(
            side_effect=[
                {"users": ["U001"]},
                {"users": ["U001", "U002", "U003"]},
            ]
        )

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        await auth.initialize()
        assert auth.member_count == 1

        await auth.refresh()
        assert auth.member_count == 3


class TestTeamAuthProperties:
    """Tests for TeamAuth properties."""

    @pytest.mark.asyncio
    async def test_member_count(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(
            return_value={"usergroups": [{"id": "S123", "handle": "dept-engineering"}]}
        )
        client.usergroups_users_list = AsyncMock(
            return_value={"users": ["U001", "U002", "U003"]}
        )

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        await auth.initialize()

        assert auth.member_count == 3

    @pytest.mark.asyncio
    async def test_is_configured_when_found(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(
            return_value={"usergroups": [{"id": "S123", "handle": "dept-engineering"}]}
        )
        client.usergroups_users_list = AsyncMock(return_value={"users": []})

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        await auth.initialize()

        assert auth.is_configured is True

    @pytest.mark.asyncio
    async def test_is_configured_when_not_found(self):
        client = MagicMock()
        client.usergroups_list = AsyncMock(return_value={"usergroups": []})

        auth = TeamAuth(client=client, usergroup_name="dept-engineering")
        await auth.initialize()

        assert auth.is_configured is False
