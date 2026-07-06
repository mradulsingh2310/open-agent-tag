"""Shared pytest fixtures for Open Agent Tag tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from testcontainers.postgres import PostgresContainer

from open_agent_tag.common.cost import CostTracker
from open_agent_tag.db.models.base import SCHEMA, Base
from open_agent_tag.db.models.enums import (
    AccessRole,
    ConversationSource,
    ConversationStatus,
    MessageRole,
    MessageType,
    PRFixRequestStatus,
    PRReviewIterationSource,
    PRReviewIterationStatus,
    PRReviewStatus,
)

# ── Database fixtures (shared between tests/db/ and tests/api/) ───────────


@pytest.fixture(scope="session")
def postgres_container():
    """Start a disposable PostgreSQL container for the entire test session."""
    with PostgresContainer("postgres:16-alpine") as pg:
        yield pg


@pytest.fixture(scope="session")
def database_url(postgres_container) -> str:
    """Return an asyncpg connection URL for the test container."""
    url = postgres_container.get_connection_url()
    return url.replace("psycopg2", "asyncpg")


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_engine(database_url):
    """Create an async engine connected to the test container."""
    engine = create_async_engine(
        database_url,
        connect_args={
            "server_settings": {"search_path": SCHEMA},
        },
    )

    async with engine.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
        await conn.execute(text(f"SET search_path TO {SCHEMA}"))

        # Create PostgreSQL enum types before create_all (models use create_type=False)
        enum_defs = {
            "conversationsource": ConversationSource,
            "conversationstatus": ConversationStatus,
            "accessrole": AccessRole,
            "messagerole": MessageRole,
            "messagetype": MessageType,
            "prreviewstatus": PRReviewStatus,
            "prreviewiterationsource": PRReviewIterationSource,
            "prreviewiterationstatus": PRReviewIterationStatus,
            "prfixrequeststatus": PRFixRequestStatus,
        }
        for enum_name, enum_type in enum_defs.items():
            vals = ", ".join(f"'{member.value}'" for member in enum_type)
            sql = (
                f"DO $$ BEGIN "
                f"CREATE TYPE {SCHEMA}.{enum_name} AS ENUM ({vals}); "
                f"EXCEPTION WHEN duplicate_object THEN NULL; "
                f"END $$"
            )
            await conn.execute(text(sql))

        await conn.run_sync(Base.metadata.create_all)

        # Create the updated_at trigger function
        await conn.execute(
            text(f"""
            CREATE OR REPLACE FUNCTION {SCHEMA}.set_updated_at()
            RETURNS TRIGGER AS $$
            BEGIN
                NEW.updated_at = now();
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
        """)
        )

        for table_name in (
            "users",
            "conversations",
            "conversation_access",
            "messages",
            "session_data",
            "memories",
        ):
            await conn.execute(
                text(f"""
                CREATE TRIGGER trg_{table_name}_updated_at
                BEFORE UPDATE ON {SCHEMA}.{table_name}
                FOR EACH ROW
                EXECUTE FUNCTION {SCHEMA}.set_updated_at();
            """)
            )

        # FTS trigger for memories
        await conn.execute(
            text(f"""
            CREATE OR REPLACE FUNCTION {SCHEMA}.memories_search_vector_update()
            RETURNS TRIGGER AS $$
            BEGIN
                NEW.search_vector = to_tsvector('english', COALESCE(NEW.content, ''));
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
        """)
        )
        await conn.execute(
            text(f"""
            CREATE TRIGGER trg_memories_search_vector
            BEFORE INSERT OR UPDATE OF content ON {SCHEMA}.memories
            FOR EACH ROW
            EXECUTE FUNCTION {SCHEMA}.memories_search_vector_update();
        """)
        )

    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine) -> AsyncIterator[AsyncSession]:
    """Yield a transactional session that is rolled back after each test."""
    async with test_engine.connect() as conn:
        txn = await conn.begin()
        session = AsyncSession(bind=conn, expire_on_commit=False)
        yield session
        await session.close()
        await txn.rollback()


@pytest_asyncio.fixture
async def user_factory(db_session):
    """Factory that creates User instances with unique emails."""
    from open_agent_tag.db.repositories.user_repo import UserRepository

    repo = UserRepository(db_session)
    counter = 0

    async def _create(email: str | None = None, display_name: str | None = None, **kwargs):
        nonlocal counter
        counter += 1
        if email is None:
            email = f"testuser{counter}@example.com"
        return await repo.create(email=email, display_name=display_name, **kwargs)

    return _create


@pytest_asyncio.fixture
async def conversation_factory(db_session, user_factory):
    """Factory that creates a Conversation with owner access."""
    from open_agent_tag.db.models.enums import ConversationSource
    from open_agent_tag.db.repositories.conversation_repo import ConversationRepository

    repo = ConversationRepository(db_session)

    async def _create(owner=None, source=ConversationSource.WEB, title=None, **kwargs):
        if owner is None:
            owner = await user_factory()
        return await repo.create(owner_id=owner.id, source=source, title=title, **kwargs)

    return _create


# ── Fixtures for test_release_notes.py ────────────────────────────────────


@pytest.fixture
def make_release_notes_generator():
    """Factory fixture for creating ReleaseNotesGenerator with mocked dependencies."""

    def _make_generator(*, agent_dispatcher=None):
        from open_agent_tag.services.release_notes import ReleaseNotesGenerator

        config = MagicMock()
        config.repos = []
        config.anthropic_api_key = "test-key"
        config.changelog_model = "claude-sonnet-4-6"
        config.changelog_triage_model = "claude-haiku-4-5-20251001"
        config.changelog_max_tool_rounds = 15
        config.confluence_base_url = "https://test.atlassian.net/wiki"
        config.confluence_changelog_parent_id = "12345"
        config.model_pricing = {}
        github = MagicMock()
        confluence = MagicMock()
        gen = ReleaseNotesGenerator(
            config=config,
            github_client=github,
            confluence_client=confluence,
            agent_dispatcher=agent_dispatcher,
        )
        return gen

    return _make_generator


@pytest.fixture
def make_tracker_and_client():
    """Factory fixture for creating CostTracker and mock TrackedAnthropic client."""

    def _make_tracker_and_client(config: MagicMock) -> tuple[CostTracker, MagicMock]:
        tracker = CostTracker("test")
        client = MagicMock()
        client.messages = MagicMock()
        return tracker, client

    return _make_tracker_and_client


@pytest.fixture
def make_repo_with_apps():
    """Factory fixture for creating a generator with Admin+Portal monorepo config."""

    def _make_repo_with_apps():
        from open_agent_tag.common.config import ChangelogAppConfig, ChangelogConfig
        from open_agent_tag.services.release_notes import ReleaseNotesGenerator

        config = MagicMock()
        config.repos = []
        config.anthropic_api_key = "test-key"
        config.changelog_model = "claude-sonnet-4-6"
        config.changelog_triage_model = "claude-haiku-4-5-20251001"
        config.changelog_max_tool_rounds = 15
        config.confluence_base_url = "https://test.atlassian.net/wiki"
        config.confluence_changelog_parent_id = "12345"
        config.model_pricing = {}
        github = MagicMock()
        confluence = MagicMock()
        gen = ReleaseNotesGenerator(
            config=config,
            github_client=github,
            confluence_client=confluence,
            agent_dispatcher=None,
        )

        admin = ChangelogAppConfig(
            name="Admin",
            staging_workflow="admin-promote-staging.yaml",
            paths=["apps/admin/**"],
        )
        portal = ChangelogAppConfig(
            name="Portal",
            staging_workflow="portal-promote-staging.yaml",
            paths=["apps/portal/**"],
        )
        repo = MagicMock()
        repo.name = "UI Monorepo"
        repo.changelog = ChangelogConfig(enabled=True, apps=[admin, portal])
        gen._config.repos = [repo]
        return gen

    return _make_repo_with_apps


# ── Common test data ───────────────────────────────────────────────────────


@pytest.fixture
def model_pricing():
    """Standard model pricing for tests."""
    return {
        "claude-haiku-4-5-20251001": {"input": 1.0, "output": 5.0},
        "claude-sonnet-4-6": {"input": 3.0, "output": 15.0},
    }


@pytest.fixture
def all_app_paths():
    """Standard monorepo app paths for testing."""
    return {
        "Admin": ["apps/admin/**"],
        "Portal": ["apps/portal/**"],
    }
