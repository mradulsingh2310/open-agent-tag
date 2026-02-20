"""MCP server that wraps ToolDispatcher tools for the Claude Agent SDK.

Includes both the original Q&A tools (code search, Confluence, Figma,
memory, GitHub PRs) and the coding-workflow tools (worktree, git ops).

The ``tool_sets`` parameter controls which tools are registered, enabling
scoped MCP servers for different agent flows (e.g. release-notes agents
only get "changelog" + "code" tools).
"""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import create_sdk_mcp_server, tool

from strike.common.context import current_thread_ts
from strike.tools.dispatcher import ToolDispatcher
from strike.services.worktree import WorktreeManager
from strike.services.git_ops import GitOpsService

# ── Tool group definitions ───────────────────────────────────────────

_TOOL_GROUPS: dict[str, set[str]] = {
    "code": {"search_code", "read_file", "list_files"},
    "confluence": {
        "search_confluence", "read_confluence_page",
        "list_confluence_images", "fetch_confluence_image",
    },
    "figma": {"browse_figma_files", "read_figma_file"},
    "memory": {"memory_search", "memory_store"},
    "github": {
        "list_pull_requests", "get_pull_request",
        "get_pr_diff", "read_pr_file",
    },
    "slack": {
        "search_slack", "read_slack_thread", "resolve_slack_link",
        "list_slack_channels", "fetch_slack_image",
    },
    "changelog": {"fetch_changelog_pr_diff"},
}


# ── Schema helpers ───────────────────────────────────────────────────

def _schema(*props: tuple[str, str, str], required: list[str] | None = None) -> dict:
    """Build a JSON Schema object from (name, type, description) tuples.

    If *required* is not provided, all properties are marked required.
    """
    properties = {}
    for name, json_type, desc in props:
        properties[name] = {"type": json_type, "description": desc}
    return {
        "type": "object",
        "properties": properties,
        "required": required if required is not None else list(properties.keys()),
    }


# Reusable property tuples
_REPO = ("repo", "string", "Repository name, e.g. 'my-org/my-repo'.")
_PR_NUMBER = ("pr_number", "integer", "Pull request number.")
_PAGE_ID = ("page_id", "string", "Confluence page ID.")


def create_strike_mcp_server(
    dispatcher: ToolDispatcher,
    worktree_manager: WorktreeManager | None = None,
    git_ops: GitOpsService | None = None,
    tool_sets: set[str] | None = None,
):
    """Build an MCP server exposing Strike tools via the given dispatcher.

    Args:
        dispatcher: Routes tool calls to the appropriate service.
        worktree_manager: If provided, registers worktree tools.
        git_ops: If provided, registers git commit/PR tools.
        tool_sets: Which tool groups to register (e.g. ``{"code", "changelog"}``).
            ``None`` means register all tools (the default for the main Slack flow).
    """
    # Compute which tool names are active
    if tool_sets is None:
        active: set[str] | None = None  # register everything
    else:
        active = set()
        for ts in tool_sets:
            active |= _TOOL_GROUPS.get(ts, set())

    def _is_active(name: str) -> bool:
        return active is None or name in active

    # Registry: name → tool function (populated below, filtered at the end)
    tool_registry: dict[str, Any] = {}

    # ── Code tools ────────────────────────────────────────────────────

    @tool(
        "search_code",
        "Search across cloned repos using grep. Returns matching lines with file paths and line numbers.",
        _schema(
            ("pattern", "string", "Grep pattern to search for across repositories."),
        ),
    )
    async def search_code(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_code", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["search_code"] = search_code

    @tool(
        "read_file",
        "Read a specific file from a cloned repo, optionally a line range.",
        _schema(
            _REPO,
            ("path", "string", "File path relative to the repository root."),
        ),
    )
    async def read_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_file", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["read_file"] = read_file

    @tool(
        "list_files",
        "List files in a repo directory, optionally filtered by glob pattern.",
        _schema(_REPO),
    )
    async def list_files(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_files", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["list_files"] = list_files

    # ── Confluence tools ──────────────────────────────────────────────

    @tool(
        "search_confluence",
        "Search Confluence pages using CQL. Returns titles, excerpts, and URLs.",
        _schema(
            ("query", "string", "CQL search query string."),
        ),
    )
    async def search_confluence(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_confluence", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["search_confluence"] = search_confluence

    @tool(
        "read_confluence_page",
        "Read a Confluence page by ID. Returns the page content as plain text.",
        _schema(_PAGE_ID),
    )
    async def read_confluence_page(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_confluence_page", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["read_confluence_page"] = read_confluence_page

    @tool(
        "list_confluence_images",
        (
            "List images on a Confluence page (attachments + external). "
            "Returns filenames, types, and sizes. Use after read_confluence_page "
            "shows [Image: ...] placeholders."
        ),
        _schema(_PAGE_ID),
    )
    async def list_confluence_images(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_confluence_images", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["list_confluence_images"] = list_confluence_images

    @tool(
        "fetch_confluence_image",
        (
            "Fetch a single image from a Confluence page for visual analysis. "
            "Use when you need to understand diagrams, screenshots, or charts."
        ),
        _schema(
            _PAGE_ID,
            ("filename", "string", "Image filename as returned by list_confluence_images."),
        ),
    )
    async def fetch_confluence_image(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("fetch_confluence_image", args)
        if isinstance(result, list):
            return {"content": result}
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["fetch_confluence_image"] = fetch_confluence_image

    # ── Figma tools ───────────────────────────────────────────────────

    @tool(
        "browse_figma_files",
        (
            "List all Figma files as a compact list (name, key, project, date). "
            "Review the list yourself and pick relevant files to read with read_figma_file."
        ),
        {"type": "object", "properties": {}},
    )
    async def browse_figma_files(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("browse_figma_files", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["browse_figma_files"] = browse_figma_files

    @tool(
        "read_figma_file",
        (
            "Read a Figma file's structure. Default depth=2 gives pages and "
            "top-level frames. To drill into a specific section, call again "
            "with that node_id and a higher depth."
        ),
        _schema(
            ("file_key", "string", "Figma file key from browse_figma_files."),
        ),
    )
    async def read_figma_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_figma_file", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["read_figma_file"] = read_figma_file

    # ── Memory tools ──────────────────────────────────────────────────

    @tool(
        "memory_search",
        "Search Strike's memory for previously learned facts, corrections, and mappings.",
        _schema(
            ("query", "string", "Natural-language search query."),
        ),
    )
    async def memory_search(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("memory_search", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["memory_search"] = memory_search

    @tool(
        "memory_store",
        "Store a fact, correction, or mapping in Strike's memory for future use.",
        _schema(
            ("content", "string", "The fact or information to remember."),
            ("category", "string", "Category label, e.g. 'correction', 'mapping', 'fact'."),
            ("source", "string", "Where this information came from."),
        ),
    )
    async def memory_store(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("memory_store", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["memory_store"] = memory_store

    # ── GitHub PR tools ───────────────────────────────────────────────

    @tool(
        "list_pull_requests",
        (
            "List open pull requests in a GitHub repo, optionally filtered by keyword. "
            "Use this to discover in-progress work when code search on main branch "
            "finds nothing relevant."
        ),
        _schema(_REPO),
    )
    async def list_pull_requests(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_pull_requests", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["list_pull_requests"] = list_pull_requests

    @tool(
        "get_pull_request",
        "Get details of a specific pull request: title, description, author, labels, and change stats.",
        _schema(_REPO, _PR_NUMBER),
    )
    async def get_pull_request(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_pull_request", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["get_pull_request"] = get_pull_request

    @tool(
        "get_pr_diff",
        "Get the file-level diff for a pull request. Use path_filter to narrow to relevant files.",
        _schema(_REPO, _PR_NUMBER),
    )
    async def get_pr_diff(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_pr_diff", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["get_pr_diff"] = get_pr_diff

    @tool(
        "read_pr_file",
        "Read a full file from a PR's head branch. Use after get_pr_diff to read specific files of interest.",
        _schema(
            _REPO,
            _PR_NUMBER,
            ("path", "string", "File path within the repository to read."),
        ),
    )
    async def read_pr_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_pr_file", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["read_pr_file"] = read_pr_file

    # ── Slack context tools ──────────────────────────────────────────

    @tool(
        "search_slack",
        (
            "Search Slack workspace messages. Supports modifiers: "
            "in:#channel, from:@user, before:, after:, is:thread, has:link."
        ),
        _schema(
            ("query", "string", "Slack search query with optional modifiers."),
        ),
    )
    async def search_slack(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_slack", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["search_slack"] = search_slack

    @tool(
        "read_slack_thread",
        (
            "Read a Slack thread. Returns verbatim messages for short threads, "
            "or a context-aware summary for longer ones."
        ),
        _schema(
            ("channel", "string", "Slack channel ID."),
            ("thread_ts", "string", "Thread timestamp identifier."),
        ),
    )
    async def read_slack_thread(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_slack_thread", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["read_slack_thread"] = read_slack_thread

    @tool(
        "resolve_slack_link",
        "Resolve a Slack permalink URL to its message content and thread context.",
        _schema(
            ("url", "string", "Slack permalink URL to resolve."),
        ),
    )
    async def resolve_slack_link(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("resolve_slack_link", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["resolve_slack_link"] = resolve_slack_link

    @tool(
        "list_slack_channels",
        "List pre-configured Slack channels with descriptions and keywords.",
        {"type": "object", "properties": {}},
    )
    async def list_slack_channels(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_slack_channels", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["list_slack_channels"] = list_slack_channels

    @tool(
        "fetch_slack_image",
        "Fetch a Slack image by file ID for visual analysis.",
        _schema(
            ("file_id", "string", "Slack file ID of the image to fetch."),
        ),
    )
    async def fetch_slack_image(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("fetch_slack_image", args)
        if isinstance(result, list):
            return {"content": result}
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["fetch_slack_image"] = fetch_slack_image

    # ── Changelog tools ──────────────────────────────────────────────

    @tool(
        "fetch_changelog_pr_diff",
        (
            "Fetch the diff for a merged PR. Optionally filter by monorepo "
            "app paths. Use when the triage flagged a PR as needing deeper "
            "analysis, or when the PR title/description is unclear."
        ),
        _schema(_REPO, _PR_NUMBER),
    )
    async def fetch_changelog_pr_diff(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("fetch_changelog_pr_diff", args)
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["fetch_changelog_pr_diff"] = fetch_changelog_pr_diff

    # ── Worktree & Git tools ─────────────────────────────────────────

    if worktree_manager is not None:

        @tool(
            "create_worktree",
            (
                "Create an isolated git worktree for making code changes. "
                "Returns the worktree path. Use this before writing code to "
                "any repo. The agent should work within the returned path. "
                "The task ID is set automatically from the current thread."
            ),
            _schema(_REPO),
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

        tool_registry["create_worktree"] = create_worktree

    if git_ops is not None:

        @tool(
            "commit_and_pr",
            (
                "Commit all changes in a worktree, push the branch, and "
                "create a pull request. Returns the PR URL."
            ),
            _schema(
                ("worktree_path", "string", "Absolute path to the git worktree directory."),
                ("commit_message", "string", "Git commit message summarising the changes."),
                ("pr_title", "string", "Title for the pull request."),
                ("pr_body", "string", "Markdown body / description for the pull request."),
            ),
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

        tool_registry["commit_and_pr"] = commit_and_pr

    # ── Assemble server ──────────────────────────────────────────────

    all_tools = [fn for name, fn in tool_registry.items() if _is_active(name)]

    return create_sdk_mcp_server(
        name="strike-tools",
        version="1.0.0",
        tools=all_tools,
    )
