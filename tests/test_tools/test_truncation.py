"""Tests for open_agent_tag.tools.truncation — layered truncation with disk persistence."""

import pytest

from open_agent_tag.tools.truncation import (
    GLOBAL_MAX_CHARS,
    PREVIEW_CHARS,
    TOOL_LIMITS,
    load_result,
    persist_result,
    process_tool_result,
)


class TestProcessToolResult:
    """Unit tests for process_tool_result."""

    def test_short_result_returned_as_is(self):
        text = "Hello, world!"
        result = process_tool_result("search_code", text)
        assert result == {"content": [{"type": "text", "text": text}]}

    def test_result_at_exact_limit_returned_as_is(self):
        limit = TOOL_LIMITS["search_code"]
        text = "x" * limit
        result = process_tool_result("search_code", text)
        assert result["content"][0]["text"] == text

    def test_result_over_limit_persisted_to_disk(self):
        limit = TOOL_LIMITS["search_code"]
        text = "A" * (limit + 1000)
        result = process_tool_result("search_code", text)
        content_text = result["content"][0]["text"]
        assert "[OUTPUT PERSISTED TO DISK" in content_text
        assert "result_id:" in content_text
        assert "process_large_result" in content_text

    def test_preview_is_first_n_chars(self):
        limit = TOOL_LIMITS["memory_search"]  # 10K
        text = "B" * (limit + 5000)
        result = process_tool_result("memory_search", text)
        content_text = result["content"][0]["text"]
        # Preview should start with first PREVIEW_CHARS of original text
        assert content_text.startswith("B" * PREVIEW_CHARS)

    def test_unknown_tool_uses_default_limit(self):
        text = "x" * 100
        result = process_tool_result("unknown_tool_xyz", text)
        assert result["content"][0]["text"] == text

    def test_unknown_tool_over_default_gets_persisted(self):
        text = "C" * 50_000  # default limit is 30K
        result = process_tool_result("unknown_tool_xyz", text)
        assert "[OUTPUT PERSISTED TO DISK" in result["content"][0]["text"]

    def test_global_max_clamps_large_tool_limit(self):
        # Even if a tool has a 50K limit, global max of 100K caps it
        text = "D" * (GLOBAL_MAX_CHARS + 1)
        result = process_tool_result("read_file", text)
        assert "[OUTPUT PERSISTED TO DISK" in result["content"][0]["text"]


class TestPersistAndLoad:
    """Tests for persist_result and load_result roundtrip."""

    def test_roundtrip(self):
        text = "The quick brown fox jumps over the lazy dog."
        result_id, preview = persist_result("test_tool", text)
        assert result_id.startswith("test_tool-")
        assert preview == text  # short text, preview == full text
        loaded = load_result(result_id)
        assert loaded == text

    def test_file_deleted_after_load(self):
        text = "ephemeral data"
        result_id, _ = persist_result("test_tool", text)
        assert load_result(result_id) == text
        # Second load should return None — file was deleted
        assert load_result(result_id) is None

    def test_load_nonexistent_returns_none(self):
        assert load_result("nonexistent-abc123") is None

    def test_preview_truncated_for_long_text(self):
        text = "E" * 10_000
        _, preview = persist_result("test_tool", text)
        assert len(preview) == PREVIEW_CHARS
        assert preview == "E" * PREVIEW_CHARS

    def test_path_traversal_sanitized(self):
        # Attempting path traversal should not escape the results dir
        assert load_result("../../etc/passwd") is None
        assert load_result("../../../etc/shadow") is None


class TestToolLimitsConfig:
    """Sanity checks on the TOOL_LIMITS configuration."""

    def test_all_limits_are_positive_ints(self):
        for tool_name, limit in TOOL_LIMITS.items():
            assert isinstance(limit, int), f"{tool_name} limit is not int"
            assert limit > 0, f"{tool_name} limit is not positive"

    def test_limits_do_not_exceed_global_max(self):
        for tool_name, limit in TOOL_LIMITS.items():
            assert limit <= GLOBAL_MAX_CHARS, (
                f"{tool_name} limit ({limit}) exceeds GLOBAL_MAX_CHARS ({GLOBAL_MAX_CHARS})"
            )

    def test_expected_tools_have_limits(self):
        expected = [
            "search_code",
            "read_file",
            "read_confluence_page",
            "get_pr_diff",
            "search_slack",
            "query_grafana_logs",
        ]
        for name in expected:
            assert name in TOOL_LIMITS, f"{name} missing from TOOL_LIMITS"
