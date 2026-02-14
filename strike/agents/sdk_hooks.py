"""Claude Agent SDK hooks for cost tracking and Slack status updates.

These hooks are injected into ClaudeAgentOptions to intercept tool calls
for observability purposes without modifying the core agent loop.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Awaitable

from claude_agent_sdk import HookMatcher
from claude_agent_sdk.types import HookInput, HookContext, HookJSONOutput

log = logging.getLogger("strike.sdk_hooks")


# -- Tool status formatting (reused from handlers/slack.py) ----------------

_TOOL_STATUS_MAP: dict[str, Callable[[dict[str, Any]], str]] = {
    "search_code": lambda inp: (
        f"Searching for '{inp.get('pattern', '')}' in {inp['repo']}..."
        if inp.get("repo")
        else f"Searching for '{inp.get('pattern', '')}' across repos..."
    ),
    "read_file": lambda inp: f"Reading {inp.get('repo', '')}/{inp.get('path', '')}...",
    "list_files": lambda inp: (
        f"Browsing {inp.get('repo', '')}/{inp['path']}..."
        if inp.get("path")
        else f"Browsing {inp.get('repo', '')} files..."
    ),
    "search_confluence": lambda inp: f"Searching docs for '{inp.get('query', '')}'...",
    "read_confluence_page": lambda _: "Reading a doc page...",
    "list_confluence_images": lambda _: "Looking at page images...",
    "fetch_confluence_image": lambda _: "Analyzing an image...",
    "browse_figma_files": lambda _: "Browsing Figma files...",
    "read_figma_file": lambda _: "Reading a design file...",
    "memory_search": lambda _: "Checking memory...",
    "memory_store": lambda _: "Saving to memory...",
    "list_pull_requests": lambda inp: f"Checking PRs in {inp.get('repo', '')}...",
    "get_pull_request": lambda inp: f"Reading PR #{inp.get('pr_number', '')} in {inp.get('repo', '')}...",
    "get_pr_diff": lambda inp: f"Reviewing changes in PR #{inp.get('pr_number', '')}...",
    "read_pr_file": lambda inp: f"Reading {inp.get('path', '')} from PR #{inp.get('pr_number', '')}...",
    "create_worktree": lambda inp: f"Setting up workspace for {inp.get('repo', '')}...",
    "commit_and_pr": lambda _: "Creating pull request...",
}


def format_tool_status(tool_name: str, tool_input: dict[str, Any]) -> str:
    """Build a human-readable status string for Slack."""
    # Strip MCP prefix (mcp__strike__search_code → search_code)
    short_name = tool_name
    if short_name.startswith("mcp__strike__"):
        short_name = short_name[len("mcp__strike__"):]

    formatter = _TOOL_STATUS_MAP.get(short_name)
    if formatter:
        try:
            return formatter(tool_input)
        except (KeyError, TypeError):
            pass
    return f"Using {short_name}..."


def build_slack_status_hook(
    set_status: Callable[[str], Awaitable[None]],
) -> Callable:
    """Create a PreToolUse hook that updates Slack typing status.

    Args:
        set_status: Async callable that sets the Slack status string.
    """

    async def slack_status_hook(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        status = format_tool_status(tool_name, tool_input)
        try:
            await set_status(status)
        except Exception:
            log.debug("Failed to update Slack status", exc_info=True)
        return {}

    return slack_status_hook


def build_hooks(
    set_status: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, list[HookMatcher]]:
    """Build the hooks dict for ClaudeAgentOptions.

    Args:
        set_status: Optional async callable to update Slack status.
                    If None, Slack status hook is omitted.
    """
    hooks: dict[str, list[HookMatcher]] = {}

    if set_status is not None:
        hooks["PreToolUse"] = [
            HookMatcher(hooks=[build_slack_status_hook(set_status)]),
        ]

    return hooks
