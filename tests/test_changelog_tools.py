"""Tests for strike.services.changelog_tools."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from strike.cost_tracker import CostTracker
from strike.services.changelog_tools import (
    CODE_SEARCH_TOOL_SCHEMAS,
    ChangelogToolDispatcher,
)


def _make_dispatcher(*, parent_tracker: CostTracker | None = None) -> ChangelogToolDispatcher:
    """Create a dispatcher with mocked dependencies."""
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


@pytest.mark.asyncio
class TestChangelogToolDispatcher:
    async def test_fetch_pr_diff(self):
        dispatcher = _make_dispatcher()
        dispatcher._github.get_pr_diff = AsyncMock(return_value="diff content")

        result = await dispatcher.dispatch("fetch_pr_diff", {"pr_number": 42})

        assert result == "diff content"
        dispatcher._github.get_pr_diff.assert_awaited_once_with(
            repo="Zeus", pr_number=42,
        )

    async def test_call_strike_agent(self):
        dispatcher = _make_dispatcher()

        with patch("strike.agent.run_agent", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = "Code search results"

            result = await dispatcher.dispatch(
                "call_strike_agent",
                {"prompt": "How does auth work?"},
            )

        assert result == "Code search results"
        mock_run.assert_awaited_once()
        call_kwargs = mock_run.call_args.kwargs
        assert call_kwargs["tools"] == CODE_SEARCH_TOOL_SCHEMAS
        assert call_kwargs["max_rounds"] == 8
        assert "code-search" in call_kwargs["system_prompt"].lower()
        # No parent tracker → no child tracker passed
        assert call_kwargs["cost_tracker"] is None

    async def test_call_strike_agent_with_parent_tracker(self):
        parent = CostTracker("parent")
        dispatcher = _make_dispatcher(parent_tracker=parent)

        with patch("strike.agent.run_agent", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = "Code search results"

            await dispatcher.dispatch(
                "call_strike_agent",
                {"prompt": "How does auth work?"},
            )

        call_kwargs = mock_run.call_args.kwargs
        # Should create and pass a child tracker
        assert call_kwargs["cost_tracker"] is not None
        assert call_kwargs["cost_tracker"].name == "code_search:Zeus"
        # Child should be rolled up into parent
        assert len(parent._children) == 1

    async def test_call_strike_agent_with_repo_hint(self):
        dispatcher = _make_dispatcher()

        with patch("strike.agent.run_agent", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = "Results"

            await dispatcher.dispatch(
                "call_strike_agent",
                {"prompt": "Find auth module", "repo": "Iris"},
            )

        call_kwargs = mock_run.call_args.kwargs
        assert "Iris" in call_kwargs["query"]

    async def test_unknown_tool(self):
        dispatcher = _make_dispatcher()

        result = await dispatcher.dispatch("nonexistent_tool", {})

        assert "Unknown tool" in result

    async def test_tool_error_returns_message(self):
        dispatcher = _make_dispatcher()
        dispatcher._github.get_pr_diff = AsyncMock(side_effect=Exception("API timeout"))

        result = await dispatcher.dispatch("fetch_pr_diff", {"pr_number": 1})

        assert "Error executing" in result
        assert "API timeout" in result


class TestCodeSearchToolSchemas:
    def test_only_code_tools_included(self):
        names = {t["name"] for t in CODE_SEARCH_TOOL_SCHEMAS}
        assert names == {"search_code", "read_file", "list_files"}

    def test_schemas_have_required_fields(self):
        for schema in CODE_SEARCH_TOOL_SCHEMAS:
            assert "name" in schema
            assert "description" in schema
            assert "input_schema" in schema
