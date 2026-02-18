"""MCP server that wraps ToolDispatcher tools for the Claude Agent SDK.

Includes both the original Q&A tools (code search, Confluence, Figma,
memory, GitHub PRs) and the coding-workflow tools (worktree, git ops).
"""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import create_sdk_mcp_server, tool

from strike.common.context import current_thread_ts
from strike.tools.dispatcher import ToolDispatcher
from strike.services.worktree import WorktreeManager
from strike.services.git_ops import GitOpsService


def create_strike_mcp_server(
    dispatcher: ToolDispatcher,
    worktree_manager: WorktreeManager | None = None,
    git_ops: GitOpsService | None = None,
):
    """Build an MCP server exposing all Strike tools via the given dispatcher.

    Each tool delegates to ``dispatcher.dispatch(tool_name, args)`` so that
    telemetry, retries, and error handling are preserved.
    """

    # ── Code tools ────────────────────────────────────────────────────

    @tool(
        "search_code",
        "Search across cloned repos using grep. Returns matching lines with file paths and line numbers.",
        {"pattern": str},
    )
    async def search_code(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_code", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "read_file",
        "Read a specific file from a cloned repo, optionally a line range.",
        {"repo": str, "path": str},
    )
    async def read_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_file", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "list_files",
        "List files in a repo directory, optionally filtered by glob pattern.",
        {"repo": str},
    )
    async def list_files(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_files", args)
        return {"content": [{"type": "text", "text": result}]}

    # ── Confluence tools ──────────────────────────────────────────────

    @tool(
        "search_confluence",
        "Search Confluence pages using CQL. Returns titles, excerpts, and URLs.",
        {"query": str},
    )
    async def search_confluence(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_confluence", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "read_confluence_page",
        "Read a Confluence page by ID. Returns the page content as plain text.",
        {"page_id": str},
    )
    async def read_confluence_page(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_confluence_page", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "list_confluence_images",
        (
            "List images on a Confluence page (attachments + external). "
            "Returns filenames, types, and sizes. Use after read_confluence_page "
            "shows [Image: ...] placeholders."
        ),
        {"page_id": str},
    )
    async def list_confluence_images(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_confluence_images", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "fetch_confluence_image",
        (
            "Fetch a single image from a Confluence page for visual analysis. "
            "Use when you need to understand diagrams, screenshots, or charts."
        ),
        {"page_id": str, "filename": str},
    )
    async def fetch_confluence_image(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("fetch_confluence_image", args)
        # dispatch returns list[dict] image content blocks for this tool
        if isinstance(result, list):
            return {"content": result}
        return {"content": [{"type": "text", "text": result}]}

    # ── Figma tools ───────────────────────────────────────────────────

    @tool(
        "browse_figma_files",
        (
            "List all Figma files as a compact list (name, key, project, date). "
            "Review the list yourself and pick relevant files to read with read_figma_file."
        ),
        {},
    )
    async def browse_figma_files(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("browse_figma_files", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "read_figma_file",
        (
            "Read a Figma file's structure. Default depth=2 gives pages and "
            "top-level frames. To drill into a specific section, call again "
            "with that node_id and a higher depth."
        ),
        {"file_key": str},
    )
    async def read_figma_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_figma_file", args)
        return {"content": [{"type": "text", "text": result}]}

    # ── Memory tools ──────────────────────────────────────────────────

    @tool(
        "memory_search",
        "Search Strike's memory for previously learned facts, corrections, and mappings.",
        {"query": str},
    )
    async def memory_search(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("memory_search", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "memory_store",
        "Store a fact, correction, or mapping in Strike's memory for future use.",
        {"content": str, "category": str, "source": str},
    )
    async def memory_store(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("memory_store", args)
        return {"content": [{"type": "text", "text": result}]}

    # ── GitHub PR tools ───────────────────────────────────────────────

    @tool(
        "list_pull_requests",
        (
            "List open pull requests in a GitHub repo, optionally filtered by keyword. "
            "Use this to discover in-progress work when code search on main branch "
            "finds nothing relevant."
        ),
        {"repo": str},
    )
    async def list_pull_requests(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_pull_requests", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "get_pull_request",
        "Get details of a specific pull request: title, description, author, labels, and change stats.",
        {"repo": str, "pr_number": int},
    )
    async def get_pull_request(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_pull_request", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "get_pr_diff",
        "Get the file-level diff for a pull request. Use path_filter to narrow to relevant files.",
        {"repo": str, "pr_number": int},
    )
    async def get_pr_diff(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_pr_diff", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "read_pr_file",
        "Read a full file from a PR's head branch. Use after get_pr_diff to read specific files of interest.",
        {"repo": str, "pr_number": int, "path": str},
    )
    async def read_pr_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_pr_file", args)
        return {"content": [{"type": "text", "text": result}]}

    # ── Slack context tools ──────────────────────────────────────────

    @tool(
        "search_slack",
        (
            "Search Slack workspace messages. Supports modifiers: "
            "in:#channel, from:@user, before:, after:, is:thread, has:link."
        ),
        {"query": str},
    )
    async def search_slack(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_slack", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "read_slack_thread",
        (
            "Read a Slack thread. Returns verbatim messages for short threads, "
            "or a context-aware summary for longer ones."
        ),
        {"channel": str, "thread_ts": str},
    )
    async def read_slack_thread(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_slack_thread", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "resolve_slack_link",
        "Resolve a Slack permalink URL to its message content and thread context.",
        {"url": str},
    )
    async def resolve_slack_link(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("resolve_slack_link", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "list_slack_channels",
        "List pre-configured Slack channels with descriptions and keywords.",
        {},
    )
    async def list_slack_channels(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_slack_channels", args)
        return {"content": [{"type": "text", "text": result}]}

    @tool(
        "fetch_slack_image",
        "Fetch a Slack image by file ID for visual analysis.",
        {"file_id": str},
    )
    async def fetch_slack_image(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("fetch_slack_image", args)
        if isinstance(result, list):
            return {"content": result}
        return {"content": [{"type": "text", "text": result}]}

    # ── Worktree & Git tools ─────────────────────────────────────────

    all_tools: list = [
        search_code,
        read_file,
        list_files,
        search_confluence,
        read_confluence_page,
        list_confluence_images,
        fetch_confluence_image,
        browse_figma_files,
        read_figma_file,
        memory_search,
        memory_store,
        list_pull_requests,
        get_pull_request,
        get_pr_diff,
        read_pr_file,
        search_slack,
        read_slack_thread,
        resolve_slack_link,
        list_slack_channels,
        fetch_slack_image,
    ]

    if worktree_manager is not None:

        @tool(
            "create_worktree",
            (
                "Create an isolated git worktree for making code changes. "
                "Returns the worktree path. Use this before writing code to "
                "any repo. The agent should work within the returned path. "
                "The task ID is set automatically from the current thread."
            ),
            {"repo": str},
        )
        async def create_worktree(args: dict[str, Any]) -> dict[str, Any]:
            task_id = current_thread_ts.get()
            path = await worktree_manager.create_worktree(
                task_id=task_id,
                repo=args["repo"],
                branch=args.get("branch"),
                new_branch=args.get("new_branch"),
                from_pr=args.get("from_pr"),
            )
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"Worktree created at {path}. Work in this directory.",
                    }
                ]
            }

        all_tools.append(create_worktree)

    if git_ops is not None:

        @tool(
            "commit_and_pr",
            (
                "Commit all changes in a worktree, push the branch, and "
                "create a pull request. Returns the PR URL."
            ),
            {"worktree_path": str, "commit_message": str, "pr_title": str, "pr_body": str},
        )
        async def commit_and_pr(args: dict[str, Any]) -> dict[str, Any]:
            pr_url = await git_ops.commit_push_pr(
                worktree_path=args["worktree_path"],
                commit_message=args["commit_message"],
                pr_title=args["pr_title"],
                pr_body=args["pr_body"],
                base=args.get("base", "main"),
            )
            return {"content": [{"type": "text", "text": f"PR created: {pr_url}"}]}

        all_tools.append(commit_and_pr)

    # ── Assemble server ──────────────────────────────────────────────

    return create_sdk_mcp_server(
        name="strike-tools",
        version="1.0.0",
        tools=all_tools,
    )
