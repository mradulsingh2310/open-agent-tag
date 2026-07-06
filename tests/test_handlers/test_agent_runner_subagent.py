"""Tests for subagent timeline visibility in agent_runner."""

from __future__ import annotations

import pytest

from open_agent_tag.agents.sdk_hooks import format_tool_status
from open_agent_tag.handlers.stream_manager import current_subagent


class TestSubagentDetection:
    """Tests for subagent_type extraction from Task ToolUseBlock."""

    def test_format_task_tool_with_subagent_type(self):
        title = format_tool_status(
            "Task", {"subagent_type": "bug-detective", "description": "investigate"}
        )
        assert title == "Delegating to bug-detective..."

    def test_format_task_tool_without_subagent_type(self):
        title = format_tool_status("Task", {"description": "something"})
        assert title == "Delegating to subagent..."


class TestSubagentMap:
    """Tests for parent_tool_use_id -> subagent_type mapping logic."""

    def test_subagent_map_tracks_task_invocation(self):
        """Simulate building the subagent_map from Task ToolUseBlock."""
        subagent_map: dict[str, str] = {}
        block_id = "toolu_abc123"
        block_input = {"subagent_type": "code-explorer", "description": "find endpoints"}
        subagent_map[block_id] = block_input.get("subagent_type", "subagent")
        assert subagent_map["toolu_abc123"] == "code-explorer"

    def test_prefix_from_parent_tool_use_id(self):
        """Subagent messages use parent_tool_use_id to look up prefix."""
        subagent_map = {"toolu_abc123": "bug-detective"}
        parent_id = "toolu_abc123"
        prefix = subagent_map.get(parent_id, "")
        title = format_tool_status(
            "mcp__open_agent_tag__search_code", {"pattern": "auth", "repo": "backend"}, prefix=prefix
        )
        assert title == "bug-detective: Searching for 'auth' in backend..."

    def test_no_prefix_without_parent_tool_use_id(self):
        """Parent-level messages have no parent_tool_use_id."""
        subagent_map = {"toolu_abc123": "bug-detective"}
        parent_id = None
        prefix = subagent_map.get(parent_id, "") if parent_id else ""
        title = format_tool_status(
            "mcp__open_agent_tag__search_code", {"pattern": "auth", "repo": "backend"}, prefix=prefix
        )
        assert title == "Searching for 'auth' in backend..."


class TestCurrentSubagentContextVar:
    """Tests for the current_subagent ContextVar."""

    def test_default_is_none(self):
        assert current_subagent.get(None) is None

    def test_set_and_get(self):
        token = current_subagent.set("bug-detective")
        assert current_subagent.get() == "bug-detective"
        current_subagent.reset(token)

    def test_reset_to_none(self):
        token = current_subagent.set("code-explorer")
        current_subagent.reset(token)
        assert current_subagent.get(None) is None
