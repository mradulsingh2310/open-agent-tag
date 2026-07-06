"""Tests for open_agent_tag.services.lucid.oauth — Lucid MCP OAuth token manager."""

from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.services.lucid.oauth import TOKEN_BUFFER_SECONDS, LucidTokenManager


@pytest.fixture
def manager():
    return LucidTokenManager(
        client_id="test-client-id",
        client_secret="test-client-secret",
        refresh_token="test-refresh-token",
        token_endpoint="https://mcp.lucid.app/oauth/token",
    )


class _FakeAiohttpCtx:
    """Mimics aiohttp's async context manager for session.post().

    aiohttp returns a context manager from session.post(), NOT the response
    directly. ``async with session.post(...) as resp:`` calls __aenter__
    which yields the response. This helper makes that explicit so tests
    break if production code drops the ``async with``.
    """

    def __init__(self, resp):
        self._resp = resp
        self._entered = False

    async def __aenter__(self):
        self._entered = True
        return self._resp

    async def __aexit__(self, *exc):
        return False


def _mock_token_response(
    access_token="new-access-token",
    expires_in=3600,
    refresh_token=None,
    status=200,
):
    """Create a mock aiohttp response for token endpoint."""
    body = {"access_token": access_token, "expires_in": expires_in}
    if refresh_token:
        body["refresh_token"] = refresh_token

    mock_resp = MagicMock()
    mock_resp.status = status
    mock_resp.json = AsyncMock(return_value=body)
    mock_resp.text = AsyncMock(return_value="error body")
    return mock_resp


def _attach_mock_session(manager, mock_resp):
    """Attach a mock session whose post() returns a proper async context manager."""
    ctx = _FakeAiohttpCtx(mock_resp)
    mock_session = AsyncMock()
    mock_session.closed = False
    mock_session.post = MagicMock(return_value=ctx)
    manager._session = mock_session
    return mock_session


# ── Init ─────────────────────────────────────────────────────────────


class TestInit:
    def test_stores_credentials(self):
        m = LucidTokenManager(
            client_id="cid",
            client_secret="csec",
            refresh_token="rt",
        )
        assert m._client_id == "cid"
        assert m._client_secret == "csec"
        assert m._refresh_token == "rt"

    def test_starts_with_no_token(self):
        m = LucidTokenManager(
            client_id="cid",
            client_secret="",
            refresh_token="rt",
        )
        assert m.current_token is None
        assert m._expires_at == 0.0


# ── current_token property ───────────────────────────────────────────


class TestCurrentToken:
    def test_returns_none_before_refresh(self, manager):
        assert manager.current_token is None

    def test_returns_token_after_refresh(self, manager):
        manager._access_token = "cached-token"
        assert manager.current_token == "cached-token"


# ── get_access_token ─────────────────────────────────────────────────


class TestGetAccessToken:
    @pytest.mark.asyncio
    async def test_refreshes_on_first_call(self, manager):
        mock_resp = _mock_token_response(access_token="fresh-token", expires_in=3600)
        _attach_mock_session(manager, mock_resp)

        token = await manager.get_access_token()
        assert token == "fresh-token"
        assert manager.current_token == "fresh-token"

    @pytest.mark.asyncio
    async def test_returns_cached_token_if_not_expired(self, manager):
        manager._access_token = "cached-token"
        manager._expires_at = time.monotonic() + 1000  # far in the future

        token = await manager.get_access_token()
        assert token == "cached-token"

    @pytest.mark.asyncio
    async def test_refreshes_when_token_expired(self, manager):
        manager._access_token = "old-token"
        manager._expires_at = time.monotonic() - 1  # already expired

        mock_resp = _mock_token_response(access_token="new-token")
        _attach_mock_session(manager, mock_resp)

        token = await manager.get_access_token()
        assert token == "new-token"


# ── _refresh ─────────────────────────────────────────────────────────


class TestRefresh:
    @pytest.mark.asyncio
    async def test_sends_correct_form_data(self, manager):
        mock_resp = _mock_token_response()
        mock_session = _attach_mock_session(manager, mock_resp)

        await manager._refresh()

        mock_session.post.assert_called_once_with(
            "https://mcp.lucid.app/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": "test-refresh-token",
                "client_id": "test-client-id",
                "client_secret": "test-client-secret",
            },
        )

    @pytest.mark.asyncio
    async def test_omits_client_secret_when_empty(self):
        m = LucidTokenManager(
            client_id="cid",
            client_secret="",
            refresh_token="rt",
        )
        mock_resp = _mock_token_response()
        mock_session = _attach_mock_session(m, mock_resp)

        await m._refresh()

        call_data = mock_session.post.call_args[1]["data"]
        assert "client_secret" not in call_data

    @pytest.mark.asyncio
    async def test_sets_expiry_with_buffer(self, manager):
        mock_resp = _mock_token_response(expires_in=7200)
        _attach_mock_session(manager, mock_resp)

        before = time.monotonic()
        await manager._refresh()
        after = time.monotonic()

        expected_min = before + 7200 - TOKEN_BUFFER_SECONDS
        expected_max = after + 7200 - TOKEN_BUFFER_SECONDS
        assert expected_min <= manager._expires_at <= expected_max

    @pytest.mark.asyncio
    async def test_defaults_expires_in_to_3600(self, manager):
        mock_resp = _mock_token_response()
        # Remove expires_in from response
        mock_resp.json = AsyncMock(return_value={"access_token": "tok"})
        _attach_mock_session(manager, mock_resp)

        before = time.monotonic()
        await manager._refresh()

        expected = before + 3600 - TOKEN_BUFFER_SECONDS
        assert manager._expires_at == pytest.approx(expected, abs=1.0)

    @pytest.mark.asyncio
    async def test_rotates_refresh_token(self, manager):
        mock_resp = _mock_token_response(
            access_token="new-access",
            refresh_token="rotated-refresh",
        )
        _attach_mock_session(manager, mock_resp)

        await manager._refresh()

        assert manager._refresh_token == "rotated-refresh"

    @pytest.mark.asyncio
    async def test_does_not_rotate_when_no_new_refresh(self, manager):
        mock_resp = _mock_token_response(access_token="new-access")
        _attach_mock_session(manager, mock_resp)

        await manager._refresh()

        assert manager._refresh_token == "test-refresh-token"

    @pytest.mark.asyncio
    async def test_raises_on_http_error(self, manager):
        mock_resp = _mock_token_response(status=401)
        _attach_mock_session(manager, mock_resp)

        with pytest.raises(RuntimeError, match="Lucid token refresh failed \\(401\\)"):
            await manager._refresh()

        # Token must NOT be updated on failure
        assert manager.current_token is None

    @pytest.mark.asyncio
    async def test_raises_on_server_error(self, manager):
        mock_resp = _mock_token_response(status=500)
        _attach_mock_session(manager, mock_resp)

        with pytest.raises(RuntimeError, match="Lucid token refresh failed \\(500\\)"):
            await manager._refresh()

    @pytest.mark.asyncio
    async def test_error_includes_response_body(self, manager):
        """Verify the error message includes the actual body from the server."""
        mock_resp = MagicMock()
        mock_resp.status = 403
        mock_resp.text = AsyncMock(return_value='{"error":"invalid_grant","description":"refresh token revoked"}')
        _attach_mock_session(manager, mock_resp)

        with pytest.raises(RuntimeError, match="refresh token revoked"):
            await manager._refresh()

    @pytest.mark.asyncio
    async def test_failure_does_not_corrupt_existing_token(self, manager):
        """If we had a valid token and refresh fails, the old token should remain."""
        # First: successful refresh
        mock_resp = _mock_token_response(access_token="good-token", expires_in=3600)
        _attach_mock_session(manager, mock_resp)
        await manager._refresh()
        assert manager.current_token == "good-token"

        # Second: force expiry, then fail the refresh
        manager._expires_at = 0.0  # expired
        mock_resp_fail = _mock_token_response(status=500)
        _attach_mock_session(manager, mock_resp_fail)

        with pytest.raises(RuntimeError):
            await manager.get_access_token()

        # The old token should still be there (not wiped to None)
        assert manager.current_token == "good-token"


# ── Full lifecycle ───────────────────────────────────────────────────


class TestLifecycle:
    """End-to-end flow: init → refresh → cache → expire → re-refresh → current_token."""

    @pytest.mark.asyncio
    async def test_full_refresh_cache_expire_cycle(self):
        m = LucidTokenManager(
            client_id="cid",
            client_secret="sec",
            refresh_token="rt-1",
        )

        # 1. First call triggers refresh
        resp1 = _mock_token_response(access_token="token-1", expires_in=3600)
        _attach_mock_session(m, resp1)
        t1 = await m.get_access_token()
        assert t1 == "token-1"
        assert m.current_token == "token-1"

        # 2. Second call returns cached (no HTTP call)
        mock_session_2 = AsyncMock()
        mock_session_2.closed = False
        mock_session_2.post = MagicMock(side_effect=AssertionError("should not be called"))
        m._session = mock_session_2
        t2 = await m.get_access_token()
        assert t2 == "token-1"  # still cached

        # 3. Force expiry, next call triggers re-refresh
        m._expires_at = 0.0
        resp3 = _mock_token_response(
            access_token="token-2",
            expires_in=7200,
            refresh_token="rt-2",  # rotated
        )
        _attach_mock_session(m, resp3)
        t3 = await m.get_access_token()
        assert t3 == "token-2"
        assert m.current_token == "token-2"
        assert m._refresh_token == "rt-2"  # rotation took effect

        await m.close()


# ── close ────────────────────────────────────────────────────────────


class TestClose:
    @pytest.mark.asyncio
    async def test_close_with_open_session(self, manager):
        mock_session = AsyncMock()
        mock_session.closed = False
        manager._session = mock_session

        await manager.close()
        mock_session.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_close_with_no_session(self, manager):
        await manager.close()  # should not raise

    @pytest.mark.asyncio
    async def test_close_with_already_closed_session(self, manager):
        mock_session = AsyncMock()
        mock_session.closed = True
        manager._session = mock_session

        await manager.close()


# ── Token persistence ────────────────────────────────────────────────


class TestTokenPersistence:
    """Verify tokens are persisted to disk and loaded on startup."""

    @pytest.mark.asyncio
    async def test_saves_tokens_after_refresh(self, tmp_path):
        cache_file = tmp_path / "tokens.json"
        m = LucidTokenManager(
            client_id="cid",
            client_secret="sec",
            refresh_token="rt-1",
            token_cache_path=cache_file,
        )
        resp = _mock_token_response(
            access_token="at-1",
            refresh_token="rt-2",
        )
        _attach_mock_session(m, resp)

        await m._refresh()

        assert cache_file.exists()
        data = json.loads(cache_file.read_text())
        assert data["refresh_token"] == "rt-2"
        assert data["access_token"] == "at-1"

    @pytest.mark.asyncio
    async def test_loads_cached_refresh_token_on_init(self, tmp_path):
        cache_file = tmp_path / "tokens.json"
        cache_file.write_text(json.dumps({
            "refresh_token": "cached-rt",
            "access_token": "old-at",
        }))

        m = LucidTokenManager(
            client_id="cid",
            client_secret="sec",
            refresh_token="env-rt",  # .env value
            token_cache_path=cache_file,
        )

        # Cache should override .env
        assert m._refresh_token == "cached-rt"

    @pytest.mark.asyncio
    async def test_falls_back_to_env_when_no_cache(self, tmp_path):
        cache_file = tmp_path / "nonexistent" / "tokens.json"

        m = LucidTokenManager(
            client_id="cid",
            client_secret="sec",
            refresh_token="env-rt",
            token_cache_path=cache_file,
        )

        assert m._refresh_token == "env-rt"

    @pytest.mark.asyncio
    async def test_survives_corrupt_cache_file(self, tmp_path):
        cache_file = tmp_path / "tokens.json"
        cache_file.write_text("not json{{{")

        m = LucidTokenManager(
            client_id="cid",
            client_secret="sec",
            refresh_token="env-rt",
            token_cache_path=cache_file,
        )

        # Should fall back to .env value, not crash
        assert m._refresh_token == "env-rt"

    @pytest.mark.asyncio
    async def test_full_rotation_persists_across_instances(self, tmp_path):
        """Simulate: instance 1 refreshes → rotated token persisted → instance 2 reads it."""
        cache_file = tmp_path / "tokens.json"

        # Instance 1: initial refresh with .env token
        m1 = LucidTokenManager(
            client_id="cid",
            client_secret="sec",
            refresh_token="rt-from-env",
            token_cache_path=cache_file,
        )
        resp1 = _mock_token_response(access_token="at-1", refresh_token="rt-rotated-1")
        _attach_mock_session(m1, resp1)
        await m1._refresh()
        await m1.close()

        # Instance 2: starts fresh, reads cache
        m2 = LucidTokenManager(
            client_id="cid",
            client_secret="sec",
            refresh_token="rt-from-env",  # stale .env value
            token_cache_path=cache_file,
        )

        # Should use the rotated token from cache, not the stale .env
        assert m2._refresh_token == "rt-rotated-1"

    @pytest.mark.asyncio
    async def test_no_cache_path_skips_persistence(self):
        m = LucidTokenManager(
            client_id="cid",
            client_secret="sec",
            refresh_token="rt",
            token_cache_path=None,
        )
        resp = _mock_token_response(access_token="at", refresh_token="rt-2")
        _attach_mock_session(m, resp)

        await m._refresh()
        # Should not raise — just silently skip persistence
        assert m._refresh_token == "rt-2"
