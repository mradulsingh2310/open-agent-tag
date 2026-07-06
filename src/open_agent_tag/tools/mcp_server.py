"""MCP server — slim orchestrator with call_tool + list_tools meta-tools.

Replaces 30+ individual @tool wrappers with 2 meta-tools that reduce
token overhead from ~2,800 tokens/turn to ~800 tokens/turn in tool schemas.

Native tools (kept with full schemas for complex validation):
  - ask_user_question — deeply nested question/option schema
  - process_large_result — always-active, small schema

The tool catalog is injected into the system prompt by prompts/builder.py.
"""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import create_sdk_mcp_server, tool

from open_agent_tag.common.context import current_thread_ts
from open_agent_tag.services.git_ops import GitOpsService
from open_agent_tag.services.rlm_reader import RLMReader
from open_agent_tag.services.worktree import WorktreeManager
from open_agent_tag.tools.ask_user import build_ask_user_tool
from open_agent_tag.tools.dispatcher import ToolDispatcher
from open_agent_tag.tools.schemas import (
    _IMAGE_TOOLS,
    _TOOL_GROUPS,
    _TOOL_SCHEMAS,
    _validate_tool_args,
    build_tool_catalog,
)
from open_agent_tag.tools.todo_write import build_todo_write_tool
from open_agent_tag.tools.truncation import load_result, process_tool_result


def _tool_result(tool_name: str, text: str) -> dict[str, Any]:
    """Route tool output through the truncation layer."""
    return process_tool_result(tool_name, text)


def _text_result(text: str) -> dict[str, Any]:
    """Plain text result — never truncated."""
    return {"content": [{"type": "text", "text": text}]}


def create_open_agent_tag_mcp_server(
    dispatcher: ToolDispatcher,
    worktree_manager: WorktreeManager | None = None,
    git_ops: GitOpsService | None = None,
    tool_sets: set[str] | None = None,
):
    """Build an MCP server exposing Open Agent Tag tools via call_tool + list_tools.

    Args:
        dispatcher: Routes tool calls to the appropriate service.
        worktree_manager: If provided, enables worktree tools via call_tool.
        git_ops: If provided, enables git commit/PR tools via call_tool.
        tool_sets: Which tool groups to register (e.g. ``{"code", "changelog"}``).
            ``None`` means register all tools.
    """
    # Compute which tool names are active
    if tool_sets is None:
        active: set[str] | None = None
    else:
        active = set()
        for ts in tool_sets:
            active |= _TOOL_GROUPS.get(ts, set())

    def _is_active(name: str) -> bool:
        return active is None or name in active

    # Build catalog text (used by list_tools and injected into system prompt)
    catalog_text = build_tool_catalog(active)

    # ── list_tools meta-tool ─────────────────────────────────────────

    @tool(
        "list_tools",
        "List all available tools with descriptions and parameter schemas.",
        {"type": "object", "properties": {}, "required": []},
    )
    async def list_tools(args: dict[str, Any]) -> dict[str, Any]:
        return _text_result(catalog_text)

    # ── call_tool meta-tool ──────────────────────────────────────────

    @tool(
        "call_tool",
        "Call a Open Agent Tag tool by name with arguments. Use list_tools to see available tools.",
        {
            "type": "object",
            "properties": {
                "tool_name": {
                    "type": "string",
                    "description": "Name of the tool to call (e.g. 'search_code', 'read_file').",
                },
                "arguments": {
                    "type": "object",
                    "description": "Arguments to pass to the tool.",
                },
            },
            "required": ["tool_name", "arguments"],
        },
    )
    async def call_tool(args: dict[str, Any]) -> dict[str, Any]:
        tool_name = args.get("tool_name", "")
        tool_args = args.get("arguments", {})

        # Check if tool is active
        if not _is_active(tool_name):
            return _text_result(
                f"Tool '{tool_name}' is not available in this context. "
                f"Use list_tools to see available tools."
            )

        # Validate arguments
        error = _validate_tool_args(tool_name, tool_args)
        if error:
            return _text_result(f"Validation error: {error}")

        # Handle worktree tool
        if tool_name == "create_worktree":
            if worktree_manager is None:
                return _text_result("Worktree tools are not available.")
            task_id = current_thread_ts.get()
            path = await worktree_manager.create_worktree(
                task_id=task_id,
                repo=tool_args["repo"],
                branch=tool_args.get("branch"),
                new_branch=tool_args.get("new_branch"),
                from_pr=tool_args.get("from_pr"),
            )
            return _text_result(f"Worktree created at {path}. Work in this directory.")

        # Handle git ops tools
        if tool_name == "git_commit":
            if git_ops is None:
                return _text_result("Git tools are not available.")
            commit_sha = await git_ops.commit_via_api(
                worktree_path=tool_args["worktree_path"],
                message=tool_args["commit_message"],
            )
            return _text_result(f"Committed (verified): {commit_sha}")

        if tool_name == "git_create_pr":
            if git_ops is None:
                return _text_result("Git tools are not available.")
            pr_url = await git_ops.create_pr_via_api(
                worktree_path=tool_args["worktree_path"],
                title=tool_args["pr_title"],
                body=tool_args["pr_body"],
                base=tool_args.get("base", "main"),
                draft=tool_args.get("draft", False),
            )
            return _text_result(f"PR created: {pr_url}")

        if tool_name == "git_pull":
            if git_ops is None:
                return _text_result("Git tools are not available.")
            result = await git_ops.pull(
                worktree_path=tool_args["worktree_path"],
            )
            return _text_result(result)

        if tool_name == "git_merge":
            if git_ops is None:
                return _text_result("Git tools are not available.")
            result = await git_ops.merge_via_api(
                worktree_path=tool_args["worktree_path"],
                source_branch=tool_args["source_branch"],
                commit_message=tool_args.get("commit_message"),
            )
            return _text_result(result)

        if tool_name == "git_status":
            if git_ops is None:
                return _text_result("Git tools are not available.")
            status = await git_ops.get_status(
                worktree_path=tool_args["worktree_path"],
            )
            return _text_result(status or "Working tree clean.")

        # Handle image tools (return image content blocks)
        if tool_name in _IMAGE_TOOLS:
            result = await dispatcher.dispatch(tool_name, tool_args)
            if isinstance(result, list):
                return {"content": result}
            return {"content": [{"type": "text", "text": result}]}

        # Standard dispatcher tools
        result = await dispatcher.dispatch(tool_name, tool_args)
        return _tool_result(tool_name, result)

    # ── process_large_result (always active) ─────────────────────────

    _rlm_reader = RLMReader()

    @tool(
        "process_large_result",
        (
            "Extract focused answers from large tool outputs that were persisted to disk. "
            "Use when a tool returned a truncated preview with a result_id."
        ),
        {
            "type": "object",
            "properties": {
                "result_id": {
                    "type": "string",
                    "description": "The result_id from a truncated tool output.",
                },
                "query": {"type": "string", "description": "What to extract from the full output."},
            },
            "required": ["result_id", "query"],
        },
    )
    async def process_large_result(args: dict[str, Any]) -> dict[str, Any]:
        text = load_result(args["result_id"])
        if not text:
            return _text_result(f"Result '{args['result_id']}' not found on disk.")
        answer = await _rlm_reader.process(text, args["query"])
        return _text_result(answer)

    # ── ask_user_question (native tool, always active) ───────────────

    ask_user_question = build_ask_user_tool()

    # ── todo_write (native tool, always active) ───────────────────

    todo_write = build_todo_write_tool()

    # ── Assemble server ──────────────────────────────────────────────

    all_tools = [list_tools, call_tool, process_large_result, ask_user_question, todo_write]

    return create_sdk_mcp_server(
        name="open-agent-tag-tools",
        version="1.0.0",
        tools=all_tools,
    )
