"""Tests for src/open_agent_tag/agents/sdk_hooks.py - SDK hooks for plan mode and Slack status.

Includes unit tests for hook builders and integration tests for hook behavior.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.agents.sdk_hooks import (
    _BLOCKED_BASH_EXACT_COMMANDS,
    _BLOCKED_BASH_PREFIXES,
    _BLOCKED_FOR_NON_ENGINEERS,
    _BLOCKED_GIT_WRITE_PATTERNS,
    _BLOCKED_IN_PLAN_MODE,
    _BLOCKED_RUNTIME_EXEC_PATTERNS,
    _LSP_GATED_TOOLS,
    _LSP_QUALIFYING_OPS,
    _TOOL_STATUS_MAP,
    build_aws_safety_hook,
    build_git_write_guard,
    build_hooks,
    build_lsp_enforcement_hook,
    build_plan_mode_guard,
    build_plan_phase_hook,
    build_runtime_exec_guard,
    build_slack_status_hook,
    build_stream_task_complete_hook,
    build_team_auth_guard,
    build_tool_sources,
    format_tool_output,
    format_tool_status,
)


class TestBlockedInPlanMode:
    """Tests for the blocked tools constant."""

    def test_blocked_tools_set(self):
        assert isinstance(_BLOCKED_IN_PLAN_MODE, set)

    def test_write_blocked(self):
        assert "Write" in _BLOCKED_IN_PLAN_MODE

    def test_edit_blocked(self):
        assert "Edit" in _BLOCKED_IN_PLAN_MODE

    def test_bash_blocked(self):
        assert "Bash" in _BLOCKED_IN_PLAN_MODE

    def test_call_tool_blocked(self):
        """call_tool is in blocked set (unwrap logic checks inner tool name)."""
        assert "mcp__open_agent_tag__call_tool" in _BLOCKED_IN_PLAN_MODE

    def test_worktree_in_call_tool_blocked_set(self):
        from open_agent_tag.agents.sdk_hooks import _CALL_TOOL_BLOCKED_IN_PLAN_MODE

        assert "create_worktree" in _CALL_TOOL_BLOCKED_IN_PLAN_MODE
        assert "git_commit" in _CALL_TOOL_BLOCKED_IN_PLAN_MODE
        assert "git_create_pr" in _CALL_TOOL_BLOCKED_IN_PLAN_MODE


class TestFormatToolStatus:
    """Tests for format_tool_status function."""

    def test_search_code_with_repo(self):
        result = format_tool_status("search_code", {"pattern": "def foo", "repo": "backend"})
        assert "Searching" in result
        assert "def foo" in result
        assert "backend" in result

    def test_search_code_without_repo(self):
        result = format_tool_status("search_code", {"pattern": "def foo"})
        assert "Searching" in result
        assert "def foo" in result

    def test_read_file(self):
        result = format_tool_status("read_file", {"repo": "backend", "path": "src/main.py"})
        assert "Reading" in result
        assert "backend" in result
        assert "src/main.py" in result

    def test_list_files_with_path(self):
        result = format_tool_status("list_files", {"repo": "backend", "path": "src/"})
        assert "Browsing" in result
        assert "backend" in result
        assert "src/" in result

    def test_list_files_without_path(self):
        result = format_tool_status("list_files", {"repo": "backend"})
        assert "Browsing" in result
        assert "backend" in result

    def test_search_confluence(self):
        result = format_tool_status("search_confluence", {"query": "API docs"})
        assert "Searching docs" in result
        assert "API docs" in result

    def test_read_confluence_page(self):
        result = format_tool_status("read_confluence_page", {})
        assert "Reading a doc page" in result

    def test_list_confluence_images(self):
        result = format_tool_status("list_confluence_images", {})
        assert "Looking at page images" in result

    def test_fetch_confluence_image(self):
        result = format_tool_status("fetch_confluence_image", {})
        assert "Analyzing an image" in result

    def test_browse_figma_files(self):
        result = format_tool_status("browse_figma_files", {})
        assert "Browsing Figma" in result

    def test_read_figma_file(self):
        result = format_tool_status("read_figma_file", {})
        assert "Reading a design file" in result

    def test_memory_search(self):
        result = format_tool_status("memory_search", {})
        assert "Checking memory" in result

    def test_memory_store(self):
        result = format_tool_status("memory_store", {})
        assert "Saving to memory" in result

    def test_list_pull_requests(self):
        result = format_tool_status("list_pull_requests", {"repo": "backend"})
        assert "Checking PRs" in result
        assert "backend" in result

    def test_get_pull_request(self):
        result = format_tool_status("get_pull_request", {"repo": "backend", "pr_number": 142})
        assert "Reading PR" in result
        assert "142" in result

    def test_get_pr_diff(self):
        result = format_tool_status("get_pr_diff", {"pr_number": 142})
        assert "Reviewing changes" in result
        assert "142" in result

    def test_read_pr_file(self):
        result = format_tool_status("read_pr_file", {"pr_number": 142, "path": "src/main.py"})
        assert "Reading" in result
        assert "src/main.py" in result
        assert "142" in result

    def test_create_worktree(self):
        result = format_tool_status("create_worktree", {"repo": "backend"})
        assert "Setting up workspace" in result
        assert "backend" in result

    def test_git_commit(self):
        result = format_tool_status("git_commit", {})
        assert "Committing changes" in result

    def test_git_create_pr(self):
        result = format_tool_status("git_create_pr", {})
        assert "Creating pull request" in result

    def test_unknown_tool(self):
        result = format_tool_status("unknown_tool", {})
        assert "Using unknown_tool" in result

    def test_mcp_prefix_stripped(self):
        result = format_tool_status("mcp__open_agent_tag__search_code", {"pattern": "test", "repo": "backend"})
        assert "Searching" in result
        assert "mcp__open_agent_tag__" not in result

    def test_formatter_error_falls_back(self):
        result = format_tool_status("search_code", {"repo": "test"})
        assert "Searching" in result

    def test_missing_required_field_falls_back(self):
        result = format_tool_status("read_pr_file", {"pr_number": 142, "path": "file.py"})
        assert "Reading" in result

    def test_task_tool_with_subagent_type(self):
        result = format_tool_status(
            "Task", {"description": "Search code", "subagent_type": "code-explorer"}
        )
        assert result == "Delegating to code-explorer..."

    def test_task_tool_without_subagent_type(self):
        result = format_tool_status("Task", {"description": "Search code"})
        assert result == "Delegating to subagent..."


class TestFormatToolStatusWithPrefix:
    """Tests for format_tool_status with subagent prefix."""

    def test_prefix_prepended(self):
        result = format_tool_status(
            "mcp__open_agent_tag__search_code",
            {"pattern": "auth", "repo": "backend"},
            prefix="bug-detective",
        )
        assert result == "bug-detective: Searching for 'auth' in backend..."

    def test_no_prefix(self):
        result = format_tool_status(
            "mcp__open_agent_tag__search_code",
            {"pattern": "auth", "repo": "backend"},
        )
        assert result == "Searching for 'auth' in backend..."

    def test_prefix_on_unknown_tool(self):
        result = format_tool_status("SomeNewTool", {}, prefix="code-explorer")
        assert result == "code-explorer: Using SomeNewTool..."


class TestBuildPlanModeGuard:
    """Tests for build_plan_mode_guard hook."""

    @pytest.mark.asyncio
    async def test_allows_when_not_plan_mode(self):
        session = MagicMock()
        session.plan_mode = False
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_when_session_is_none(self):
        session_holder = [None]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_blocks_write_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "Plan mode is active" in result["hookSpecificOutput"]["permissionDecisionReason"]

    @pytest.mark.asyncio
    async def test_blocks_edit_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {"tool_name": "Edit"},
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_bash_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {"tool_name": "Bash"},
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_mcp_worktree_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {
                "tool_name": "mcp__open_agent_tag__call_tool",
                "tool_input": {"tool_name": "create_worktree", "arguments": {"repo": "test"}},
            },
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_mcp_commit_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {
                "tool_name": "mcp__open_agent_tag__call_tool",
                "tool_input": {"tool_name": "git_commit", "arguments": {}},
            },
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_allows_read_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {"tool_name": "Read"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_glob_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {"tool_name": "Glob"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_grep_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {"tool_name": "Grep"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_mcp_read_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result = await guard(
            {"tool_name": "mcp__open_agent_tag__read_file"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_respects_plan_mode_toggle(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        result1 = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )
        assert result1["hookSpecificOutput"]["permissionDecision"] == "deny"

        session.plan_mode = False
        result2 = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )
        assert result2 == {}


class TestBuildSlackStatusHook:
    """Tests for build_slack_status_hook."""

    @pytest.mark.asyncio
    async def test_calls_set_status_with_formatted_string(self):
        set_status = AsyncMock()
        hook = build_slack_status_hook(set_status)

        await hook(
            {
                "tool_name": "search_code",
                "tool_input": {"pattern": "test", "repo": "backend"},
            },
            "tool_id_123",
            MagicMock(),
        )

        set_status.assert_called_once()
        call_arg = set_status.call_args[0][0]
        assert "Searching" in call_arg

    @pytest.mark.asyncio
    async def test_returns_empty_dict(self):
        set_status = AsyncMock()
        hook = build_slack_status_hook(set_status)

        result = await hook(
            {"tool_name": "Read", "tool_input": {}},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_handles_missing_tool_input(self):
        set_status = AsyncMock()
        hook = build_slack_status_hook(set_status)

        await hook(
            {"tool_name": "Read"},
            "tool_id_123",
            MagicMock(),
        )

        set_status.assert_called_once()

    @pytest.mark.asyncio
    async def test_handles_set_status_error(self):
        set_status = AsyncMock(side_effect=RuntimeError("Slack error"))
        hook = build_slack_status_hook(set_status)

        result = await hook(
            {"tool_name": "Read", "tool_input": {}},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_handles_mcp_prefixed_tools(self):
        set_status = AsyncMock()
        hook = build_slack_status_hook(set_status)

        await hook(
            {
                "tool_name": "mcp__open_agent_tag__search_code",
                "tool_input": {"pattern": "test", "repo": "backend"},
            },
            "tool_id_123",
            MagicMock(),
        )

        call_arg = set_status.call_args[0][0]
        assert "Searching" in call_arg


class TestBuildHooks:
    """Tests for build_hooks function."""

    def test_creates_pre_tool_hook_with_no_args(self):
        result = build_hooks()
        assert "PreToolUse" in result
        assert len(result["PreToolUse"]) == 1
        assert len(result["PreToolUse"][0].hooks) == 4  # interrupt + aws_safety + runtime_exec + git_write

    def test_creates_pre_tool_hook_with_status(self):
        set_status = AsyncMock()
        result = build_hooks(set_status=set_status)

        assert "PreToolUse" in result
        assert len(result["PreToolUse"]) == 1
        assert len(result["PreToolUse"][0].hooks) == 5  # status + interrupt + aws_safety + runtime_exec + git_write

    def test_creates_pre_tool_hook_with_session_holder(self):
        session_holder = [None]
        result = build_hooks(session_holder=session_holder)

        assert "PreToolUse" in result
        assert len(result["PreToolUse"]) == 1
        assert (
            len(result["PreToolUse"][0].hooks) == 6
        )  # touch + plan_guard + interrupt + aws_safety + runtime_exec + git_write

    def test_creates_all_hooks(self):
        set_status = AsyncMock()
        session_holder = [None]
        result = build_hooks(set_status=set_status, session_holder=session_holder)

        assert "PreToolUse" in result
        assert len(result["PreToolUse"]) == 1
        assert (
            len(result["PreToolUse"][0].hooks) == 7
        )  # touch + status + plan_guard + interrupt + aws_safety + runtime_exec + git_write

    def test_hooks_are_hook_matchers(self):
        set_status = AsyncMock()
        result = build_hooks(set_status=set_status)

        from claude_agent_sdk import HookMatcher

        assert isinstance(result["PreToolUse"][0], HookMatcher)


class TestBuildAwsSafetyHook:
    """Tests for build_aws_safety_hook."""

    @pytest.mark.asyncio
    async def test_blocks_aws_ecs_command(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "aws ecs describe-services"},
            },
            "tool_id",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "AWS CLI" in result["hookSpecificOutput"]["permissionDecisionReason"]

    @pytest.mark.asyncio
    async def test_blocks_aws_s3_command(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "aws s3 ls"}},
            "tool_id",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_aws_ecr_command(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "aws ecr describe-repositories"},
            },
            "tool_id",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_aws_exact_command(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "aws"}},
            "tool_id",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_aws_with_leading_spaces(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "  aws ecs list-clusters"}},
            "tool_id",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_aws_with_uppercase(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "AWS s3 ls"}},
            "tool_id",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_allows_git_command(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git status"}},
            "tool_id",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_ls_command(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "ls -la"}},
            "tool_id",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_ignores_non_bash_tools(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {"tool_name": "Write", "tool_input": {"file_path": "/tmp/test.txt"}},
            "tool_id",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_ignores_read_tool(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {"tool_name": "Read", "tool_input": {"file_path": "/tmp/test.txt"}},
            "tool_id",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_does_not_block_non_aws_prefixed_commands(self):
        hook = build_aws_safety_hook()

        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "awsome-cli deploy"}},
            "tool_id",
            MagicMock(),
        )

        assert result == {}


class TestBuildRuntimeExecGuard:
    """Tests for build_runtime_exec_guard hook."""

    @pytest.mark.asyncio
    async def test_blocks_mvn_exec_plugin(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "mvn exec:java -Dexec.mainClass=com.Main"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_mvn_spring_boot_run(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "mvn spring-boot:run"}},
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_allows_mvn_compile(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "mvn compile"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_mvn_test(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "mvn test"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_mvn_package(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "mvn clean package -DskipTests"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_blocks_python_direct(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "python script.py"}},
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_python3_direct(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "python3 -c 'import os; print(os.environ)'"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_poetry_run_python(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "poetry run python script.py"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_allows_poetry_run_pytest(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "poetry run pytest tests/"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_poetry_install(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "poetry install"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_pytest_wrapper(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "pytest tests/ -v"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_blocks_chained_python(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "cd /work && python main.py"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_ignores_non_bash_tools(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {"tool_name": "Write", "tool_input": {"file_path": "/tmp/test.py"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_buf_commands(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "buf lint"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_commands(self):
        hook = build_runtime_exec_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git status"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}


class TestBuildGitWriteGuard:
    """Tests for build_git_write_guard hook.

    The git write guard is the runtime enforcement layer for the bot
    identity model — it blocks ``git commit`` and ``git push`` from
    the Bash tool so the agent is forced to use the ``git_commit`` and
    ``git_create_pr`` MCP tools (which go through the GitHub Git Data
    API and produce signed, bot-authored commits).

    Tests are organized into three groups:
      1. Commands that MUST be blocked (commit + push family)
      2. Commands that MUST be allowed (status, diff, fetch, add, etc.)
      3. False-positive guards (substring matches, non-Bash tools)
    """

    # ── Should be BLOCKED ──────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_blocks_git_commit_with_message(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git commit -m 'fix bug'"}},
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
        # Error message must point the agent at the right alternative
        reason = result["hookSpecificOutput"]["permissionDecisionReason"]
        assert "git_commit" in reason

    @pytest.mark.asyncio
    async def test_blocks_bare_git_commit(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git commit"}},
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_git_commit_amend(self):
        """`git commit --amend` is still a commit — must be blocked."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git commit --amend --no-edit"}},
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_git_commit_tree(self):
        """`git commit-tree` is the low-level plumbing equivalent of commit
        and is the way someone who knows git internals would try to bypass
        a naive `git commit` block. The word-boundary regex must catch it
        because `-` is a non-word character (so `\\bcommit\\b` matches
        `commit-tree`)."""
        hook = build_git_write_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "git commit-tree abc123 -m 'msg' -p def456"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_git_push(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git push"}},
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_git_push_with_remote(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}},
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_git_push_force_long(self):
        """`--force` would silently overwrite verified bot commits with
        unverified local ones. This is the most dangerous form of push."""
        hook = build_git_write_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "git push --force origin feature"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_git_push_force_short(self):
        """`-f` is the short form of --force; same risk."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git push -f origin feat"}},
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_chained_commit_with_cd(self):
        """Chained command: `cd /tmp && git commit ...`. The regex matches
        anywhere in the command string, not just the start."""
        hook = build_git_write_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "cd /work && git commit -m 'msg'"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_add_then_commit_chain(self):
        """`git add . && git commit -m ...` is the most natural pattern an
        agent would try. Even though `git add` is allowed, the chained
        commit must still be blocked."""
        hook = build_git_write_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "git add . && git commit -m 'fix'"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_commit_then_push_chain(self):
        """`git commit && git push` — the entire pipeline must be blocked
        even though it would have been blocked at the commit step alone."""
        hook = build_git_write_guard()
        result = await hook(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "git commit -m 'x' && git push"},
            },
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_case_insensitive(self):
        """Some shells/tools normalize case. The regex uses re.I."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "GIT COMMIT -m 'x'"}},
            "tool_id",
            MagicMock(),
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    # ── Should be ALLOWED ──────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_allows_git_status(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git status"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_status_porcelain(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git status --porcelain"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_diff(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git diff HEAD~1"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_log(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git log --oneline -10"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_show(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git show HEAD"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_fetch(self):
        """`git fetch` MUST be allowed — it's used by both git_ops.py:191
        (post-commit sync) and the manual conflict resolution flow that
        the merge_via_api error message instructs the agent to follow."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git fetch origin main"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_rev_parse(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git rev-parse HEAD"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_ls_files(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git ls-files -s"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_add(self):
        """The current policy explicitly allows `git add` and `git stage`
        — they only stage the index, never create a commit object. The
        commit step alone is the chokepoint."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git add file.py"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_add_all(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git add -A"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_stage(self):
        """`git stage` is an alias for `git add` and must be allowed too."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git stage src/"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_restore_staged(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git restore --staged file.py"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_reset_soft(self):
        """Plain `git reset` (without --hard) is allowed — it un-stages
        but doesn't destroy work."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git reset HEAD~1"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_checkout(self):
        """Plain checkout for navigation; harmless."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git checkout other-branch"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_branch_list(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git branch -l"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_git_rebase(self):
        """Rebase is intentionally NOT in the block list — the prompt
        discourages it but it's structurally neutralized by the rest of
        the architecture (rebased commits can't reach the remote). See
        the long discussion in coding_agent.txt."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "git rebase main"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    # ── False-positive guards ─────────────────────────────────────

    @pytest.mark.asyncio
    async def test_does_not_match_substring_in_other_word(self):
        """The regex uses word boundaries — `committed` should NOT match
        `commit`, and `pushed` should NOT match `push`. Both are not
        real subcommands but a buggy regex could trip on them."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": "echo 'just committed a file'"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_does_not_match_unrelated_commands(self):
        """Commands that happen to contain 'git' as a substring of an
        unrelated word must not be blocked."""
        hook = build_git_write_guard()
        for cmd in (
            "mkdir my-git-repo",
            "echo 'this commit message has the word commit'",
            "ls /usr/share/git-core",  # `git-core` is a substring containing "git "?
        ):
            result = await hook(
                {"tool_name": "Bash", "tool_input": {"command": cmd}},
                "tool_id",
                MagicMock(),
            )
            assert result == {}, f"Command was unexpectedly blocked: {cmd!r}"

    @pytest.mark.asyncio
    async def test_ignores_non_bash_tools(self):
        """Edit, Write, Read tools must pass through untouched even if
        their input contains the literal string 'git commit'."""
        hook = build_git_write_guard()
        for tool_name in ("Write", "Edit", "Read", "mcp__open_agent_tag__call_tool"):
            result = await hook(
                {
                    "tool_name": tool_name,
                    "tool_input": {"file_path": "/tmp/git commit notes.txt"},
                },
                "tool_id",
                MagicMock(),
            )
            assert result == {}, f"Hook fired on non-Bash tool: {tool_name}"

    @pytest.mark.asyncio
    async def test_ignores_empty_command(self):
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash", "tool_input": {"command": ""}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_handles_missing_tool_input(self):
        """Defensive: a malformed hook payload missing tool_input must
        not crash the hook (which would crash the entire agent loop)."""
        hook = build_git_write_guard()
        result = await hook(
            {"tool_name": "Bash"},  # no tool_input
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    # ── Pattern table sanity ──────────────────────────────────────

    def test_blocked_patterns_table_has_commit_and_push(self):
        """Defends against someone accidentally emptying the pattern
        list during a refactor. The table is the source of truth and
        must contain at least these two entries."""
        labels = {label for _, label in _BLOCKED_GIT_WRITE_PATTERNS}
        assert "git commit" in labels
        assert "git push" in labels

    def test_blocked_patterns_table_uses_word_boundaries(self):
        """Every pattern in the table must use word boundaries on both
        sides — otherwise we risk false positives like `git committed`."""
        for pattern, _ in _BLOCKED_GIT_WRITE_PATTERNS:
            src = pattern.pattern
            assert src.startswith("\\bgit"), f"Pattern missing leading \\b: {src}"
            assert src.endswith("\\b"), f"Pattern missing trailing \\b: {src}"


class TestBlockedBashPatterns:
    """Tests for blocked bash pattern constants."""

    def test_prefixes_are_tuple(self):
        assert isinstance(_BLOCKED_BASH_PREFIXES, tuple)

    def test_exact_commands_are_set(self):
        assert isinstance(_BLOCKED_BASH_EXACT_COMMANDS, set)

    def test_aws_space_prefix(self):
        assert "aws " in _BLOCKED_BASH_PREFIXES

    def test_aws_exact_command(self):
        assert "aws" in _BLOCKED_BASH_EXACT_COMMANDS


class TestToolStatusMap:
    """Tests for tool status formatters."""

    def test_all_formatters_are_callable(self):
        for tool_name, formatter in _TOOL_STATUS_MAP.items():
            assert callable(formatter), f"{tool_name} formatter is not callable"

    def test_all_formatters_return_string(self):
        for tool_name, formatter in _TOOL_STATUS_MAP.items():
            try:
                result = formatter(
                    {
                        "repo": "test",
                        "pattern": "test",
                        "query": "test",
                        "path": "test",
                        "pr_number": 1,
                    }
                )
                assert isinstance(result, str), f"{tool_name} formatter returned {type(result)}"
            except (KeyError, TypeError):
                pass


class TestHooksIntegration:
    """Integration tests for hook combinations."""

    @pytest.mark.asyncio
    async def test_plan_mode_guard_and_status_hook_together(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        set_status = AsyncMock()

        hooks = build_hooks(set_status=set_status, session_holder=session_holder)

        assert "PreToolUse" in hooks
        assert len(hooks["PreToolUse"]) == 1
        assert (
            len(hooks["PreToolUse"][0].hooks) == 7
        )  # touch + status + plan_guard + interrupt + aws_safety + runtime_exec + git_write

    @pytest.mark.asyncio
    async def test_multiple_tool_calls_in_plan_mode(self):
        session = MagicMock()
        session.plan_mode = True
        session_holder = [session]

        guard = build_plan_mode_guard(session_holder)

        # Direct tools that should be blocked
        direct_blocked = ["Write", "Edit", "Bash"]
        for tool_name in direct_blocked:
            result = await guard(
                {"tool_name": tool_name},
                "tool_id",
                MagicMock(),
            )
            assert result["hookSpecificOutput"]["permissionDecision"] == "deny", (
                f"{tool_name} should be blocked"
            )

        # call_tool wrapping blocked inner tools
        for inner_name in ["create_worktree", "git_commit", "git_create_pr"]:
            result = await guard(
                {
                    "tool_name": "mcp__open_agent_tag__call_tool",
                    "tool_input": {"tool_name": inner_name, "arguments": {}},
                },
                "tool_id",
                MagicMock(),
            )
            assert result["hookSpecificOutput"]["permissionDecision"] == "deny", (
                f"call_tool({inner_name}) should be blocked"
            )

        # Tools that should be allowed
        allowed_tools = [
            "Read",
            "Glob",
            "Grep",
            "mcp__open_agent_tag__call_tool",  # with safe inner tool
        ]
        for tool_name in allowed_tools:
            input_data = {"tool_name": tool_name}
            if tool_name == "mcp__open_agent_tag__call_tool":
                input_data["tool_input"] = {"tool_name": "search_code", "arguments": {}}
            result = await guard(input_data, "tool_id", MagicMock())
            assert result == {}, f"{tool_name} should be allowed"

    @pytest.mark.asyncio
    async def test_status_hook_with_various_tools(self):
        set_status = AsyncMock()
        hook = build_slack_status_hook(set_status)

        test_cases = [
            ("search_code", {"pattern": "foo", "repo": "bar"}, "Searching"),
            ("read_file", {"repo": "backend", "path": "main.py"}, "Reading"),
            ("list_files", {"repo": "backend", "path": "src/"}, "Browsing"),
            ("get_pull_request", {"repo": "backend", "pr_number": 142}, "Reading PR"),
            ("create_worktree", {"repo": "backend"}, "Setting up workspace"),
        ]

        for tool_name, tool_input, expected_keyword in test_cases:
            set_status.reset_mock()
            await hook(
                {"tool_name": tool_name, "tool_input": tool_input},
                "tool_id",
                MagicMock(),
            )
            call_arg = set_status.call_args[0][0]
            assert expected_keyword in call_arg, (
                f"{tool_name} status should contain '{expected_keyword}'"
            )


class TestBuildLspEnforcementHook:
    """Tests for build_lsp_enforcement_hook."""

    @pytest.mark.asyncio
    async def test_tracks_lsp_go_to_definition(self):
        hook = build_lsp_enforcement_hook()

        result = await hook(
            {"tool_name": "LSP", "tool_input": {"operation": "goToDefinition"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

        # After LSP usage, Edit should pass without warning
        result = await hook(
            {"tool_name": "Edit", "tool_input": {"file_path": "/tmp/test.py"}},
            "tool_id",
            MagicMock(),
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_warns_on_edit_without_lsp(self):
        hook = build_lsp_enforcement_hook()

        with patch("open_agent_tag.agents.sdk_hooks.log") as mock_log:
            result = await hook(
                {"tool_name": "Edit", "tool_input": {"file_path": "/tmp/test.py"}},
                "tool_id",
                MagicMock(),
            )
            assert result == {}
            mock_log.warning.assert_called_once()
            assert "without prior LSP" in mock_log.warning.call_args[0][0]

    @pytest.mark.asyncio
    async def test_warns_on_write_without_lsp(self):
        hook = build_lsp_enforcement_hook()

        with patch("open_agent_tag.agents.sdk_hooks.log") as mock_log:
            result = await hook(
                {"tool_name": "Write", "tool_input": {"file_path": "/tmp/new.py"}},
                "tool_id",
                MagicMock(),
            )
            assert result == {}
            mock_log.warning.assert_called_once()

    @pytest.mark.asyncio
    async def test_ignores_non_qualifying_lsp_ops(self):
        hook = build_lsp_enforcement_hook()

        # Non-qualifying LSP op shouldn't count
        await hook(
            {"tool_name": "LSP", "tool_input": {"operation": "diagnostics"}},
            "tool_id",
            MagicMock(),
        )

        with patch("open_agent_tag.agents.sdk_hooks.log") as mock_log:
            await hook(
                {"tool_name": "Edit", "tool_input": {"file_path": "/tmp/test.py"}},
                "tool_id",
                MagicMock(),
            )
            mock_log.warning.assert_called_once()

    @pytest.mark.asyncio
    async def test_find_references_qualifies(self):
        hook = build_lsp_enforcement_hook()

        await hook(
            {"tool_name": "LSP", "tool_input": {"operation": "findReferences"}},
            "tool_id",
            MagicMock(),
        )

        with patch("open_agent_tag.agents.sdk_hooks.log") as mock_log:
            await hook(
                {"tool_name": "Edit", "tool_input": {"file_path": "/tmp/test.py"}},
                "tool_id",
                MagicMock(),
            )
            mock_log.warning.assert_not_called()

    @pytest.mark.asyncio
    async def test_allows_non_gated_tools_without_lsp(self):
        hook = build_lsp_enforcement_hook()

        with patch("open_agent_tag.agents.sdk_hooks.log") as mock_log:
            result = await hook(
                {"tool_name": "Read", "tool_input": {"file_path": "/tmp/test.py"}},
                "tool_id",
                MagicMock(),
            )
            assert result == {}
            mock_log.warning.assert_not_called()


class TestBuildHooksWithLsp:
    """Tests for build_hooks with lsp_enabled flag."""

    def test_lsp_enabled_adds_enforcement_hook(self):
        result = build_hooks(lsp_enabled=True)
        assert "PreToolUse" in result
        # interrupt + aws_safety + runtime_exec + git_write + lsp_enforcement = 5
        assert len(result["PreToolUse"][0].hooks) == 5

    def test_lsp_disabled_by_default(self):
        result = build_hooks()
        # interrupt + aws_safety + runtime_exec + git_write = 4
        assert len(result["PreToolUse"][0].hooks) == 4

    def test_lsp_with_all_hooks(self):
        set_status = AsyncMock()
        session_holder = [None]
        result = build_hooks(
            set_status=set_status,
            session_holder=session_holder,
            lsp_enabled=True,
        )
        # touch + status + plan_guard + interrupt + aws_safety + runtime_exec + git_write + lsp_enforcement = 8
        assert len(result["PreToolUse"][0].hooks) == 8


class TestLspConstants:
    """Tests for LSP-related constants."""

    def test_gated_tools(self):
        assert "Edit" in _LSP_GATED_TOOLS
        assert "Write" in _LSP_GATED_TOOLS

    def test_qualifying_ops(self):
        assert "goToDefinition" in _LSP_QUALIFYING_OPS
        assert "findReferences" in _LSP_QUALIFYING_OPS
        assert "hover" in _LSP_QUALIFYING_OPS


class TestBlockedForNonEngineers:
    """Tests for the blocked tools for non-engineers constant."""

    def test_blocked_tools_is_set(self):
        assert isinstance(_BLOCKED_FOR_NON_ENGINEERS, set)

    def test_write_blocked(self):
        assert "Write" in _BLOCKED_FOR_NON_ENGINEERS

    def test_edit_blocked(self):
        assert "Edit" in _BLOCKED_FOR_NON_ENGINEERS

    def test_bash_blocked(self):
        assert "Bash" in _BLOCKED_FOR_NON_ENGINEERS

    def test_call_tool_blocked(self):
        """call_tool is in blocked set (unwrap logic checks inner tool name)."""
        assert "mcp__open_agent_tag__call_tool" in _BLOCKED_FOR_NON_ENGINEERS

    def test_worktree_in_call_tool_blocked_set(self):
        from open_agent_tag.agents.sdk_hooks import _CALL_TOOL_BLOCKED_IN_PLAN_MODE

        assert "create_worktree" in _CALL_TOOL_BLOCKED_IN_PLAN_MODE
        assert "git_commit" in _CALL_TOOL_BLOCKED_IN_PLAN_MODE
        assert "git_create_pr" in _CALL_TOOL_BLOCKED_IN_PLAN_MODE


class TestBuildTeamAuthGuard:
    """Tests for build_team_auth_guard hook."""

    @pytest.mark.asyncio
    async def test_allows_when_can_code_is_true(self):
        session = MagicMock()
        session.can_code = True
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_when_session_is_none(self):
        session_holder = [None]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_blocks_write_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "engineering team" in result["hookSpecificOutput"]["permissionDecisionReason"]
        assert "Galen" in result["hookSpecificOutput"]["permissionDecisionReason"]

    @pytest.mark.asyncio
    async def test_blocks_edit_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "Edit"},
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_bash_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "Bash"},
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_create_worktree_via_call_tool_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {
                "tool_name": "mcp__open_agent_tag__call_tool",
                "tool_input": {"tool_name": "create_worktree", "arguments": {"repo": "test"}},
            },
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_blocks_git_commit_via_call_tool_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {
                "tool_name": "mcp__open_agent_tag__call_tool",
                "tool_input": {"tool_name": "git_commit", "arguments": {}},
            },
            "tool_id_123",
            MagicMock(),
        )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    @pytest.mark.asyncio
    async def test_allows_read_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "Read"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_glob_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "Glob"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_grep_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "Grep"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_search_code_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "mcp__open_agent_tag__search_code"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_allows_task_when_can_code_false(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result = await guard(
            {"tool_name": "Task"},
            "tool_id_123",
            MagicMock(),
        )

        assert result == {}

    @pytest.mark.asyncio
    async def test_respects_can_code_toggle(self):
        session = MagicMock()
        session.can_code = False
        session_holder = [session]

        guard = build_team_auth_guard(session_holder)

        result1 = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )
        assert result1["hookSpecificOutput"]["permissionDecision"] == "deny"

        session.can_code = True
        result2 = await guard(
            {"tool_name": "Write"},
            "tool_id_123",
            MagicMock(),
        )
        assert result2 == {}


class TestBuildHooksWithCanCode:
    """Tests for build_hooks with can_code parameter."""

    def test_can_code_true_does_not_add_team_guard(self):
        session_holder = [None]
        result = build_hooks(session_holder=session_holder, can_code=True)

        assert "PreToolUse" in result
        # touch + plan_guard + interrupt + aws_safety + runtime_exec + git_write = 6 (no team auth guard)
        hooks_count = len(result["PreToolUse"][0].hooks)
        assert hooks_count == 6

    def test_can_code_false_adds_team_guard(self):
        session_holder = [None]
        result = build_hooks(session_holder=session_holder, can_code=False)

        assert "PreToolUse" in result
        # touch + plan_guard + team_auth + interrupt + aws_safety + runtime_exec + git_write = 7
        hooks_count = len(result["PreToolUse"][0].hooks)
        assert hooks_count == 7

    def test_can_code_defaults_to_true(self):
        session_holder = [None]
        result = build_hooks(session_holder=session_holder)

        assert "PreToolUse" in result
        # Default can_code=True, so no team auth guard
        hooks_count = len(result["PreToolUse"][0].hooks)
        assert hooks_count == 6

    def test_stream_task_complete_hook_always_registered(self):
        """The stream task complete hook is always in PostToolUse hooks."""
        result = build_hooks()
        assert "PostToolUse" in result
        # logging + stream_task_complete = 2
        assert len(result["PostToolUse"][0].hooks) == 2


class TestStreamTaskCompleteHook:
    """Tests for build_stream_task_complete_hook."""

    @pytest.mark.asyncio
    async def test_noop_when_no_tool_use_id(self):
        hook = build_stream_task_complete_hook()
        result = await hook(
            {"tool_name": "Read", "tool_input": {}},
            None,
            {},
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_noop_when_no_active_stream(self):
        hook = build_stream_task_complete_hook()
        result = await hook(
            {"tool_name": "Read", "tool_input": {}},
            "tool_123",
            {},
        )
        assert result == {}

    @pytest.mark.asyncio
    async def test_appends_complete_task(self):
        from open_agent_tag.handlers.stream_manager import StreamSession, current_stream

        stream = MagicMock(spec=StreamSession)
        stream.is_active = True
        stream.append_task = AsyncMock()
        token = current_stream.set(stream)

        try:
            hook = build_stream_task_complete_hook()
            result = await hook(
                {
                    "tool_name": "mcp__open_agent_tag__search_code",
                    "tool_input": {"pattern": "auth", "repo": "backend"},
                    "tool_response": "Found 5 results",
                },
                "tool_456",
                {},
            )
            assert result == {}
            stream.append_task.assert_awaited_once()
            call_kwargs = stream.append_task.call_args.kwargs
            assert call_kwargs["task_id"] == "tool_456"
            assert call_kwargs["title"] == "Searching for 'auth' in backend..."
            assert call_kwargs["status"] == "complete"
            assert call_kwargs["output"]  # should have output summary
        finally:
            current_stream.reset(token)

    @pytest.mark.asyncio
    async def test_appends_error_task_on_error_response(self):
        from open_agent_tag.handlers.stream_manager import StreamSession, current_stream

        stream = MagicMock(spec=StreamSession)
        stream.is_active = True
        stream.append_task = AsyncMock()
        token = current_stream.set(stream)

        try:
            hook = build_stream_task_complete_hook()
            await hook(
                {
                    "tool_name": "Read",
                    "tool_input": {},
                    "tool_response": "Error: file not found",
                },
                "tool_789",
                {},
            )
            stream.append_task.assert_awaited_once()
            call_kwargs = stream.append_task.call_args.kwargs
            assert call_kwargs["status"] == "error"
        finally:
            current_stream.reset(token)

    @pytest.mark.asyncio
    async def test_dict_response_not_marked_as_error(self):
        """Dict/object tool responses should never be string-matched for error detection."""
        from open_agent_tag.handlers.stream_manager import StreamSession, current_stream

        stream = MagicMock(spec=StreamSession)
        stream.is_active = True
        stream.append_task = AsyncMock()
        token = current_stream.set(stream)

        try:
            hook = build_stream_task_complete_hook()
            await hook(
                {
                    "tool_name": "Read",
                    "tool_input": {},
                    "tool_response": {"content": "Error: some detail in a dict"},
                },
                "tool_dict",
                {},
            )
            call_kwargs = stream.append_task.call_args.kwargs
            assert call_kwargs["status"] == "complete"
        finally:
            current_stream.reset(token)

    @pytest.mark.asyncio
    async def test_is_error_flag_marks_error(self):
        """When input_data contains is_error=True, status should be error."""
        from open_agent_tag.handlers.stream_manager import StreamSession, current_stream

        stream = MagicMock(spec=StreamSession)
        stream.is_active = True
        stream.append_task = AsyncMock()
        token = current_stream.set(stream)

        try:
            hook = build_stream_task_complete_hook()
            await hook(
                {
                    "tool_name": "Bash",
                    "tool_input": {"command": "ls"},
                    "tool_response": "some output",
                    "is_error": True,
                },
                "tool_flag",
                {},
            )
            call_kwargs = stream.append_task.call_args.kwargs
            assert call_kwargs["status"] == "error"
        finally:
            current_stream.reset(token)

    @pytest.mark.asyncio
    async def test_error_space_prefix_marks_error(self):
        """String responses starting with 'Error ' should be marked as error."""
        from open_agent_tag.handlers.stream_manager import StreamSession, current_stream

        stream = MagicMock(spec=StreamSession)
        stream.is_active = True
        stream.append_task = AsyncMock()
        token = current_stream.set(stream)

        try:
            hook = build_stream_task_complete_hook()
            await hook(
                {
                    "tool_name": "Read",
                    "tool_input": {},
                    "tool_response": "Error reading file: permission denied",
                },
                "tool_err2",
                {},
            )
            call_kwargs = stream.append_task.call_args.kwargs
            assert call_kwargs["status"] == "error"
        finally:
            current_stream.reset(token)

    @pytest.mark.asyncio
    async def test_noop_when_stream_inactive(self):
        from open_agent_tag.handlers.stream_manager import StreamSession, current_stream

        stream = MagicMock(spec=StreamSession)
        stream.is_active = False
        token = current_stream.set(stream)

        try:
            hook = build_stream_task_complete_hook()
            await hook(
                {"tool_name": "Read", "tool_input": {}},
                "tool_123",
                {},
            )
            stream.append_task.assert_not_called()
        finally:
            current_stream.reset(token)


class TestStreamTaskCompleteHookSubagent:
    """Tests for PostToolUse hook with subagent prefix."""

    @pytest.mark.asyncio
    async def test_subagent_prefix_in_title(self):
        """When current_subagent is set, title should include prefix."""
        from open_agent_tag.handlers.stream_manager import current_stream, current_subagent

        mock_stream = AsyncMock()
        mock_stream.is_active = True
        stream_token = current_stream.set(mock_stream)
        subagent_token = current_subagent.set("bug-detective")

        hook = build_stream_task_complete_hook()
        await hook(
            {
                "tool_name": "mcp__open_agent_tag__search_code",
                "tool_input": {"pattern": "auth", "repo": "backend"},
                "tool_response": "results",
            },
            "tool_123",
            {"signal": None},
        )

        mock_stream.append_task.assert_awaited_once()
        call_kwargs = mock_stream.append_task.call_args.kwargs
        assert call_kwargs["title"] == "bug-detective: Searching for 'auth' in backend..."
        assert call_kwargs["status"] == "complete"

        current_stream.reset(stream_token)
        current_subagent.reset(subagent_token)

    @pytest.mark.asyncio
    async def test_no_subagent_no_prefix(self):
        """When current_subagent is None, title has no prefix."""
        from open_agent_tag.handlers.stream_manager import current_stream, current_subagent

        mock_stream = AsyncMock()
        mock_stream.is_active = True
        stream_token = current_stream.set(mock_stream)

        hook = build_stream_task_complete_hook()
        await hook(
            {
                "tool_name": "mcp__open_agent_tag__search_code",
                "tool_input": {"pattern": "auth", "repo": "backend"},
                "tool_response": "results",
            },
            "tool_123",
            {"signal": None},
        )

        call_kwargs = mock_stream.append_task.call_args.kwargs
        assert call_kwargs["title"] == "Searching for 'auth' in backend..."

        current_stream.reset(stream_token)


class TestFormatToolOutput:
    """Tests for format_tool_output()."""

    def test_search_code_counts_matches(self):
        response = "src/auth.py:10: def login()\nsrc/auth.py:20: def logout()"
        result = format_tool_output(
            "mcp__open_agent_tag__search_code", {"pattern": "auth", "repo": "backend"}, response
        )
        assert "Found 2 matches" in result
        assert "'auth'" in result
        assert "backend" in result

    def test_read_file_counts_lines(self):
        response = "line1\nline2\nline3\n"
        result = format_tool_output(
            "mcp__open_agent_tag__read_file", {"repo": "backend", "path": "main.py"}, response
        )
        assert "Read" in result
        assert "lines" in result
        assert "backend/main.py" in result

    def test_list_files_counts_files(self):
        response = "file1.py\nfile2.py\n\nfile3.py"
        result = format_tool_output(
            "mcp__open_agent_tag__list_files", {"repo": "backend", "path": "src"}, response
        )
        assert "Listed 3 files" in result

    def test_git_commit_output(self):
        response = "Committed (verified): abc123def456"
        result = format_tool_output("mcp__open_agent_tag__git_commit", {}, response)
        assert "Committed" in result

    def test_git_create_pr_extracts_number(self):
        response = "Created PR #42 in backend"
        result = format_tool_output("mcp__open_agent_tag__git_create_pr", {}, response)
        assert result == "Created PR #42"

    def test_git_create_pr_no_number(self):
        response = "Pull request created successfully"
        result = format_tool_output("mcp__open_agent_tag__git_create_pr", {}, response)
        assert result == "Created pull request"

    def test_search_confluence(self):
        result = format_tool_output(
            "mcp__open_agent_tag__search_confluence", {"query": "auth docs"}, "results"
        )
        assert result == "Found results for 'auth docs'"

    def test_fallback_truncates_at_200(self):
        response = "x" * 300
        result = format_tool_output("unknown_tool", {}, response)
        assert len(result) == 203  # 200 + "..."
        assert result.endswith("...")

    def test_fallback_short_response(self):
        result = format_tool_output("unknown_tool", {}, "short")
        assert result == "short"


class TestBuildToolSources:
    """Tests for build_tool_sources()."""

    def test_returns_empty_when_no_repo_manager(self):
        result = build_tool_sources(
            "mcp__open_agent_tag__read_file", {"repo": "backend", "path": "a.py"}, None
        )
        assert result == []

    def test_returns_empty_for_non_file_tools(self):
        repo_manager = MagicMock()
        result = build_tool_sources("mcp__open_agent_tag__search_confluence", {"query": "x"}, repo_manager)
        assert result == []

    def test_returns_empty_when_no_repo(self):
        repo_manager = MagicMock()
        result = build_tool_sources("mcp__open_agent_tag__read_file", {"path": "a.py"}, repo_manager)
        assert result == []

    def test_returns_source_with_url(self):
        repo_manager = MagicMock()
        repo_manager.github_url.return_value = "https://github.com/org/backend/blob/main/src/auth.py"
        result = build_tool_sources(
            "mcp__open_agent_tag__read_file",
            {"repo": "backend", "path": "src/auth.py"},
            repo_manager,
        )
        assert len(result) == 1
        assert result[0]["type"] == "url"
        assert result[0]["url"] == "https://github.com/org/backend/blob/main/src/auth.py"
        assert result[0]["text"] == "backend/src/auth.py"

    def test_returns_empty_when_github_url_empty(self):
        repo_manager = MagicMock()
        repo_manager.github_url.return_value = ""
        result = build_tool_sources(
            "mcp__open_agent_tag__read_file", {"repo": "unknown", "path": "a.py"}, repo_manager
        )
        assert result == []

    def test_passes_line_numbers(self):
        repo_manager = MagicMock()
        repo_manager.github_url.return_value = "https://github.com/org/backend/blob/main/a.py#L10-L20"
        build_tool_sources(
            "mcp__open_agent_tag__read_file",
            {"repo": "backend", "path": "a.py", "start_line": 10, "end_line": 20},
            repo_manager,
        )
        repo_manager.github_url.assert_called_once_with("backend", "a.py", 10, 20)


class TestStreamTaskCompleteHookWithOutput:
    """Tests for build_stream_task_complete_hook with output/sources."""

    @pytest.mark.asyncio
    async def test_passes_output_and_sources_on_complete(self):
        from open_agent_tag.handlers.stream_manager import current_stream

        mock_stream = AsyncMock()
        mock_stream.is_active = True
        token = current_stream.set(mock_stream)

        repo_manager = MagicMock()
        repo_manager.github_url.return_value = "https://github.com/org/backend/blob/main/auth.py"

        hook = build_stream_task_complete_hook(repo_manager=repo_manager)
        await hook(
            {
                "tool_name": "mcp__open_agent_tag__read_file",
                "tool_input": {"repo": "backend", "path": "auth.py"},
                "tool_response": "line1\nline2\nline3",
            },
            "tool_99",
            {},
        )

        call_kwargs = mock_stream.append_task.call_args.kwargs
        assert call_kwargs["status"] == "complete"
        assert "Read 3 lines" in call_kwargs["output"]
        assert call_kwargs["sources"][0]["url"] == "https://github.com/org/backend/blob/main/auth.py"

        current_stream.reset(token)

    @pytest.mark.asyncio
    async def test_no_output_on_error(self):
        from open_agent_tag.handlers.stream_manager import current_stream

        mock_stream = AsyncMock()
        mock_stream.is_active = True
        token = current_stream.set(mock_stream)

        hook = build_stream_task_complete_hook()
        await hook(
            {
                "tool_name": "mcp__open_agent_tag__read_file",
                "tool_input": {"repo": "backend", "path": "missing.py"},
                "tool_response": "Error: file not found",
            },
            "tool_100",
            {},
        )

        call_kwargs = mock_stream.append_task.call_args.kwargs
        assert call_kwargs["status"] == "error"
        assert call_kwargs["output"] == ""
        assert call_kwargs["sources"] is None

        current_stream.reset(token)


class TestBuildPlanPhaseHook:
    """Tests for build_plan_phase_hook()."""

    @pytest.mark.asyncio
    async def test_updates_plan_title_on_search(self):
        from open_agent_tag.handlers.stream_manager import current_stream

        mock_stream = AsyncMock()
        mock_stream.is_active = True
        token = current_stream.set(mock_stream)

        hook = build_plan_phase_hook()
        await hook(
            {"tool_name": "mcp__open_agent_tag__search_code", "tool_input": {"pattern": "auth"}},
            "tool_1",
            {},
        )

        mock_stream.update_plan_title.assert_awaited_once_with("Searching codebase...")
        current_stream.reset(token)

    @pytest.mark.asyncio
    async def test_noop_for_unmapped_tool(self):
        from open_agent_tag.handlers.stream_manager import current_stream

        mock_stream = AsyncMock()
        mock_stream.is_active = True
        token = current_stream.set(mock_stream)

        hook = build_plan_phase_hook()
        await hook(
            {"tool_name": "WebSearch", "tool_input": {}},
            "tool_1",
            {},
        )

        mock_stream.update_plan_title.assert_not_awaited()
        current_stream.reset(token)

    @pytest.mark.asyncio
    async def test_noop_when_no_stream(self):
        hook = build_plan_phase_hook()
        result = await hook(
            {"tool_name": "mcp__open_agent_tag__search_code", "tool_input": {}},
            "tool_1",
            {},
        )
        assert result == {}
