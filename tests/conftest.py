"""Shared pytest fixtures for Strike tests."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from strike.common.cost import CostTracker


# ── Fixtures for test_changelog_tools.py ──────────────────────────────────


@pytest.fixture
def make_changelog_dispatcher():
    """Factory fixture for creating ChangelogToolDispatcher with mocked dependencies."""

    def _make_dispatcher(*, parent_tracker: CostTracker | None = None):
        from strike.services.changelog_tools import ChangelogToolDispatcher

        github = MagicMock()
        config = MagicMock()
        config.anthropic_api_key = "test-key"
        agent_dispatcher = MagicMock()
        return ChangelogToolDispatcher(
            github_client=github,
            repo_name="Zeus",
            config=config,
            agent_dispatcher=agent_dispatcher,
            parent_tracker=parent_tracker,
        )

    return _make_dispatcher


# ── Fixtures for test_release_notes.py ────────────────────────────────────


@pytest.fixture
def make_release_notes_generator():
    """Factory fixture for creating ReleaseNotesGenerator with mocked dependencies."""

    def _make_generator(*, agent_dispatcher=None):
        from strike.services.release_notes import ReleaseNotesGenerator

        config = MagicMock()
        config.repos = []
        config.anthropic_api_key = "test-key"
        config.changelog_model = "claude-sonnet-4-5-20250929"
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
    """Factory fixture for creating a generator with Athena+Apollo monorepo config."""

    def _make_repo_with_apps():
        from strike.services.release_notes import ReleaseNotesGenerator
        from strike.common.config import ChangelogAppConfig, ChangelogConfig

        config = MagicMock()
        config.repos = []
        config.anthropic_api_key = "test-key"
        config.changelog_model = "claude-sonnet-4-5-20250929"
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

        athena = ChangelogAppConfig(
            name="Athena",
            staging_workflow="athena-promote-staging.yaml",
            paths=["apps/athena/**"],
        )
        apollo = ChangelogAppConfig(
            name="Apollo",
            staging_workflow="apollo-promote-staging.yaml",
            paths=["apps/apollo/**"],
        )
        repo = MagicMock()
        repo.name = "UI Monorepo"
        repo.changelog = ChangelogConfig(enabled=True, apps=[athena, apollo])
        gen._config.repos = [repo]
        return gen

    return _make_repo_with_apps


# ── Common test data ───────────────────────────────────────────────────────


@pytest.fixture
def model_pricing():
    """Standard model pricing for tests."""
    return {
        "claude-haiku-4-5-20251001": {"input": 1.0, "output": 5.0},
        "claude-sonnet-4-5-20250929": {"input": 3.0, "output": 15.0},
    }


@pytest.fixture
def all_app_paths():
    """Standard monorepo app paths for testing."""
    return {
        "Athena": ["apps/athena/**"],
        "Apollo": ["apps/apollo/**"],
    }
