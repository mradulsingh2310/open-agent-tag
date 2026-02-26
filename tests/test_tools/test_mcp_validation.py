"""Tests for _validate_tool_args in strike.tools.mcp_server."""

import pytest

from strike.tools.mcp_server import _validate_tool_args, _TOOL_SCHEMAS


class TestValidateToolArgs:
    """Unit tests for the _validate_tool_args helper."""

    def test_valid_tool_and_args(self):
        result = _validate_tool_args("search_code", {"pattern": "def main"})
        assert result is None

    def test_valid_tool_multiple_required_args(self):
        result = _validate_tool_args(
            "read_file", {"repo": "org/repo", "path": "src/main.py"}
        )
        assert result is None

    def test_unknown_tool_name(self):
        result = _validate_tool_args("fake_tool", {})
        assert result is not None
        assert "Unknown tool: 'fake_tool'" in result
        assert "Valid tools:" in result
        # Should list at least some known tools
        assert "search_code" in result

    def test_missing_required_arg(self):
        result = _validate_tool_args("search_code", {})
        assert result is not None
        assert "Missing required args" in result
        assert "pattern" in result

    def test_missing_one_of_multiple_required(self):
        result = _validate_tool_args("read_file", {"repo": "org/repo"})
        assert result is not None
        assert "Missing required args" in result
        assert "path" in result

    def test_wrong_type_string_expected(self):
        result = _validate_tool_args("search_code", {"pattern": 123})
        assert result is not None
        assert "must be string" in result
        assert "got int" in result

    def test_wrong_type_integer_expected(self):
        result = _validate_tool_args(
            "get_pull_request", {"repo": "org/repo", "pr_number": "not-a-number"}
        )
        assert result is not None
        assert "must be integer" in result
        assert "got str" in result

    def test_extra_args_are_allowed(self):
        result = _validate_tool_args(
            "search_code", {"pattern": "test", "extra_field": "ignored"}
        )
        assert result is None

    def test_empty_args_for_no_required_fields(self):
        result = _validate_tool_args("browse_figma_files", {})
        assert result is None

    def test_empty_args_for_tool_with_empty_required(self):
        result = _validate_tool_args("list_slack_channels", {})
        assert result is None

    def test_all_tool_schemas_are_valid_dicts(self):
        """Sanity check: every entry in _TOOL_SCHEMAS is a well-formed schema."""
        for name, schema in _TOOL_SCHEMAS.items():
            assert isinstance(schema, dict), f"{name} schema is not a dict"
            assert "type" in schema, f"{name} schema missing 'type'"
            assert "properties" in schema, f"{name} schema missing 'properties'"
