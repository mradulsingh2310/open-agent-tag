"""API test fixtures — httpx.AsyncClient + test FastAPI app.

Uses the shared testcontainer from tests/conftest.py.
Overrides get_session to use the per-test transactional session.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from strike.api.app import create_app
from strike.db.engine import get_session
from strike.services.app_services import AppServices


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


@pytest_asyncio.fixture
async def api_app(db_session: AsyncSession):
    """Create a test FastAPI app with the DB session overridden."""
    services = _make_mock_services()
    app = create_app(services)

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


def auth_headers(email: str = "testuser@example.com") -> dict[str, str]:
    """Helper to build auth headers for API requests."""
    return {"X-User-Email": email}
