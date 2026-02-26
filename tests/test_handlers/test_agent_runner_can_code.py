"""Tests for strike/handlers/agent_runner.py - build_options with can_code parameter."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from strike.common.flags import MessageFlags
from strike.handlers.agent_runner import build_options


def _make_config(
    claude_model: str = "claude-haiku-4-5-20251001",
    proxy_port: int = 8082,
    anthropic_api_key: str = "sk-test-key",
    lsp_enabled: bool = False,
    lsp_plugin_dirs: list = None,
) -> MagicMock:
    """Build a minimal mock Settings for build_options tests."""
    config = MagicMock()
    config.claude_model = claude_model
    config.proxy_port = proxy_port
    config.anthropic_api_key = anthropic_api_key
    config.lsp_enabled = lsp_enabled
    config.lsp_plugin_dirs = lsp_plugin_dirs or []
    return config


class TestBuildOptionsWithCanCode:
    """Tests for build_options with can_code parameter."""

    def test_can_code_true_includes_all_tools(self):
        config = _make_config()
        client = MagicMock()
        session_holder = [None]
        mcp_server = MagicMock()

        options = build_options(
            flags=MessageFlags(),
            config=config,
            channel="C123",
            thread_ts="1234567890.123456",
            client=client,
            session_holder=session_holder,
            mcp_server=mcp_server,
            start_time=1000.0,
            worktree_root=None,
            repo_manager=None,
            can_code=True,
        )

        allowed = options.allowed_tools
        assert "Write" in allowed
        assert "Edit" in allowed
        assert "Bash" in allowed
        assert "mcp__strike__*" in allowed

    def test_can_code_false_removes_coding_tools(self):
        config = _make_config()
        client = MagicMock()
        session_holder = [None]
        mcp_server = MagicMock()

        options = build_options(
            flags=MessageFlags(),
            config=config,
            channel="C123",
            thread_ts="1234567890.123456",
            client=client,
            session_holder=session_holder,
            mcp_server=mcp_server,
            start_time=1000.0,
            worktree_root=None,
            repo_manager=None,
            can_code=False,
        )

        allowed = options.allowed_tools
        assert "Write" not in allowed
        assert "Edit" not in allowed
        assert "Bash" not in allowed

    def test_can_code_false_keeps_read_tools(self):
        config = _make_config()
        client = MagicMock()
        session_holder = [None]
        mcp_server = MagicMock()

        options = build_options(
            flags=MessageFlags(),
            config=config,
            channel="C123",
            thread_ts="1234567890.123456",
            client=client,
            session_holder=session_holder,
            mcp_server=mcp_server,
            start_time=1000.0,
            worktree_root=None,
            repo_manager=None,
            can_code=False,
        )

        allowed = options.allowed_tools
        assert "Read" in allowed
        assert "Glob" in allowed
        assert "Grep" in allowed
        assert "Task" in allowed
        assert "WebSearch" in allowed
        assert "WebFetch" in allowed

    def test_can_code_false_removes_mcp_coding_tools(self):
        config = _make_config()
        client = MagicMock()
        session_holder = [None]
        mcp_server = MagicMock()

        options = build_options(
            flags=MessageFlags(),
            config=config,
            channel="C123",
            thread_ts="1234567890.123456",
            client=client,
            session_holder=session_holder,
            mcp_server=mcp_server,
            start_time=1000.0,
            worktree_root=None,
            repo_manager=None,
            can_code=False,
        )

        allowed = options.allowed_tools
        assert "mcp__strike__create_worktree" not in allowed
        assert "mcp__strike__commit_and_pr" not in allowed

    def test_can_code_defaults_to_true(self):
        config = _make_config()
        client = MagicMock()
        session_holder = [None]
        mcp_server = MagicMock()

        options = build_options(
            flags=MessageFlags(),
            config=config,
            channel="C123",
            thread_ts="1234567890.123456",
            client=client,
            session_holder=session_holder,
            mcp_server=mcp_server,
            start_time=1000.0,
            worktree_root=None,
            repo_manager=None,
        )

        allowed = options.allowed_tools
        assert "Write" in allowed
        assert "Edit" in allowed
        assert "Bash" in allowed
