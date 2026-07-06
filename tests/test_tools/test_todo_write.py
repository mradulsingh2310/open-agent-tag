"""Tests for the todo_write native MCP tool."""

from __future__ import annotations

import pytest

from open_agent_tag.tools.todo_write import _TODO_SCHEMA, build_todo_write_tool


class TestTodoWriteSchema:
    """Verify the schema is well-formed."""

    def test_schema_requires_todos(self):
        assert "todos" in _TODO_SCHEMA["properties"]
        assert _TODO_SCHEMA["required"] == ["todos"]

    def test_todos_is_array_of_objects(self):
        items = _TODO_SCHEMA["properties"]["todos"]["items"]
        assert items["type"] == "object"
        assert set(items["required"]) == {"id", "content", "status"}

    def test_status_enum_values(self):
        items = _TODO_SCHEMA["properties"]["todos"]["items"]
        status_prop = items["properties"]["status"]
        assert status_prop["type"] == "string"
        assert set(status_prop["enum"]) == {"pending", "in_progress", "completed"}


class TestTodoWriteTool:
    """Functional tests for the todo_write tool handler."""

    @pytest.fixture()
    def tool_fn(self):
        """Build and return the raw async handler from the SdkMcpTool."""
        t = build_todo_write_tool()
        # The @tool decorator returns an SdkMcpTool; the async handler
        # is on the .handler attribute.
        return t.handler

    @pytest.mark.asyncio
    async def test_empty_todos_returns_error(self, tool_fn):
        result = await tool_fn({"todos": []})
        text = result["content"][0]["text"]
        assert "Error" in text
        assert "No todos" in text

    @pytest.mark.asyncio
    async def test_missing_todos_key_returns_error(self, tool_fn):
        result = await tool_fn({})
        text = result["content"][0]["text"]
        assert "Error" in text

    @pytest.mark.asyncio
    async def test_single_pending_todo(self, tool_fn):
        result = await tool_fn({
            "todos": [{"id": "1", "content": "Set up project", "status": "pending"}],
        })
        text = result["content"][0]["text"]
        assert "0/1 completed" in text
        assert "[ ] Set up project" in text

    @pytest.mark.asyncio
    async def test_single_completed_todo(self, tool_fn):
        result = await tool_fn({
            "todos": [{"id": "1", "content": "Done task", "status": "completed"}],
        })
        text = result["content"][0]["text"]
        assert "1/1 completed" in text
        assert "[x] Done task" in text

    @pytest.mark.asyncio
    async def test_in_progress_uses_tilde_icon(self, tool_fn):
        result = await tool_fn({
            "todos": [{"id": "1", "content": "Working on it", "status": "in_progress"}],
        })
        text = result["content"][0]["text"]
        assert "[~] Working on it" in text

    @pytest.mark.asyncio
    async def test_mixed_statuses_counted_correctly(self, tool_fn):
        result = await tool_fn({
            "todos": [
                {"id": "1", "content": "First", "status": "completed"},
                {"id": "2", "content": "Second", "status": "in_progress"},
                {"id": "3", "content": "Third", "status": "pending"},
                {"id": "4", "content": "Fourth", "status": "completed"},
            ],
        })
        text = result["content"][0]["text"]
        assert "2/4 completed" in text
        assert "[x] First" in text
        assert "[~] Second" in text
        assert "[ ] Third" in text
        assert "[x] Fourth" in text

    @pytest.mark.asyncio
    async def test_full_replace_semantics(self, tool_fn):
        """Each call returns only the todos passed — no server-side state accumulation."""
        # First call: 3 items
        r1 = await tool_fn({
            "todos": [
                {"id": "1", "content": "A", "status": "pending"},
                {"id": "2", "content": "B", "status": "pending"},
                {"id": "3", "content": "C", "status": "pending"},
            ],
        })
        assert "0/3 completed" in r1["content"][0]["text"]

        # Second call: only 2 items (full replace, not append)
        r2 = await tool_fn({
            "todos": [
                {"id": "1", "content": "A", "status": "completed"},
                {"id": "4", "content": "D", "status": "pending"},
            ],
        })
        text2 = r2["content"][0]["text"]
        assert "1/2 completed" in text2
        assert "B" not in text2
        assert "C" not in text2

    @pytest.mark.asyncio
    async def test_missing_content_shows_placeholder(self, tool_fn):
        result = await tool_fn({
            "todos": [{"id": "1", "status": "pending"}],
        })
        text = result["content"][0]["text"]
        assert "(no content)" in text

    @pytest.mark.asyncio
    async def test_unknown_status_defaults_to_pending_icon(self, tool_fn):
        result = await tool_fn({
            "todos": [{"id": "1", "content": "Mystery", "status": "unknown"}],
        })
        text = result["content"][0]["text"]
        assert "[ ] Mystery" in text

    @pytest.mark.asyncio
    async def test_response_format_is_mcp_content_block(self, tool_fn):
        """Verify the response shape matches MCP tool response format."""
        result = await tool_fn({
            "todos": [{"id": "1", "content": "Check format", "status": "pending"}],
        })
        assert "content" in result
        assert isinstance(result["content"], list)
        assert len(result["content"]) == 1
        assert result["content"][0]["type"] == "text"
        assert isinstance(result["content"][0]["text"], str)

    @pytest.mark.asyncio
    async def test_all_completed(self, tool_fn):
        result = await tool_fn({
            "todos": [
                {"id": "1", "content": "A", "status": "completed"},
                {"id": "2", "content": "B", "status": "completed"},
                {"id": "3", "content": "C", "status": "completed"},
            ],
        })
        text = result["content"][0]["text"]
        assert "3/3 completed" in text

    @pytest.mark.asyncio
    async def test_preserves_todo_order(self, tool_fn):
        result = await tool_fn({
            "todos": [
                {"id": "3", "content": "Third", "status": "pending"},
                {"id": "1", "content": "First", "status": "pending"},
                {"id": "2", "content": "Second", "status": "pending"},
            ],
        })
        text = result["content"][0]["text"]
        lines = [l.strip() for l in text.split("\n") if l.strip().startswith("[")]
        assert lines[0] == "[ ] Third"
        assert lines[1] == "[ ] First"
        assert lines[2] == "[ ] Second"
