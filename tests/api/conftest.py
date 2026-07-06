"""API test fixtures — httpx.AsyncClient + test FastAPI app.

Uses the shared testcontainer from tests/conftest.py.
Overrides get_session to use the per-test transactional session.
JWT auth is bypassed in tests by injecting mock claims into request.state
via a test-only middleware override (no real JumpCloud connectivity needed).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from open_agent_tag.api.app import create_app
from open_agent_tag.db.engine import get_session
from open_agent_tag.services.app_services import AppServices


def _make_mock_services() -> AppServices:
    """Create a minimal AppServices with mocks for API testing.

    API CRUD tests don't need real SDK/MCP — only the DB session matters.
    """
    return AppServices(
        config=MagicMock(),
        dispatcher=MagicMock(),
        mcp_server=MagicMock(),
        session_store=MagicMock(),
        sdk_manager=MagicMock(),
    )


class _InjectClaimsMiddleware:
    """Test-only pure ASGI middleware that injects JWT claims from X-Test-Sub header.

    In tests, instead of sending a real JWT:
        headers={"X-Test-Sub": "test-sub-123", "X-Test-Email": "user@example.com"}

    The claims are injected into request.state.jwt_claims so that
    get_current_user() works without the JWTAuthMiddleware.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        sub = request.headers.get("X-Test-Sub")
        if sub and request.url.path.startswith("/api/v1/"):
            email = request.headers.get("X-Test-Email", f"{sub}@example.com")
            ext: dict = {"email": email}
            name = request.headers.get("X-Test-Name")
            if name:
                ext["name"] = name
            request.state.jwt_claims = {
                "sub": sub,
                "ext": ext,
            }
        await self.app(scope, receive, send)


@pytest_asyncio.fixture
async def api_app(db_session: AsyncSession):
    """Create a test FastAPI app with the DB session overridden.

    The real JWTAuthMiddleware is skipped because _InjectClaimsMiddleware
    populates request.state.jwt_claims before the route handler runs.
    """
    services = _make_mock_services()
    app = create_app(services)

    # Inject claims middleware — added after create_app so it runs *before*
    # JWTAuthMiddleware in the Starlette middleware stack (LIFO execution order).
    app.add_middleware(_InjectClaimsMiddleware)

    # Override get_session to use the per-test transactional session
    async def _override_get_session():
        yield db_session

    app.dependency_overrides[get_session] = _override_get_session
    yield app
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def client(api_app) -> AsyncClient:
    """httpx.AsyncClient for making API requests to the test app."""
    transport = ASGITransport(app=api_app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def auth_headers(
    email: str = "testuser@example.com",
    sub: str | None = None,
    name: str | None = None,
) -> dict[str, str]:
    """Helper to build test auth headers.

    Instead of a real JWT, tests use X-Test-Sub / X-Test-Email headers
    which are picked up by _InjectClaimsMiddleware.
    """
    resolved_sub = sub or email.split("@")[0].replace(".", "-")
    headers = {
        "X-Test-Sub": resolved_sub,
        "X-Test-Email": email,
    }
    if name is not None:
        headers["X-Test-Name"] = name
    return headers
