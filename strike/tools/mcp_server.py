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

from strike.common.context import current_thread_ts, current_slack_context
from strike.tools.dispatcher import ToolDispatcher
from strike.tools.truncation import process_tool_result, load_result
from strike.services.worktree import WorktreeManager
from strike.services.git_ops import GitOpsService
from strike.services.rlm_reader import RLMReader


def _tool_result(tool_name: str, text: str) -> dict[str, Any]:
    """Route tool output through the truncation layer (per-tool limits + disk persistence)."""
    return process_tool_result(tool_name, text)


def _text_result(text: str) -> dict[str, Any]:
    """Plain text result — for errors, confirmations, and other non-tool outputs (never truncated)."""
    return {"content": [{"type": "text", "text": text}]}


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
        "list_slack_channels", "fetch_slack_image", "fetch_slack_file",
    },
    "changelog": {"fetch_changelog_pr_diff"},
    "jam": {
        "get_jam_details", "get_jam_console_logs", "get_jam_network_requests",
        "get_jam_screenshot", "get_jam_user_events", "get_jam_video_transcript",
        "analyze_jam_video",
    },
    "grafana": {
        "query_grafana_logs", "search_grafana_dashboards",
    },
    "lucid": {
        "search_lucid_documents", "get_lucid_document",
        "get_lucid_document_pages", "export_lucid_diagram",
    },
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

# ── Tool schema registry ────────────────────────────────────────────

_TOOL_SCHEMAS: dict[str, dict] = {
    "search_code": _schema(
        ("pattern", "string", "Grep pattern to search for across repositories."),
    ),
    "read_file": _schema(
        _REPO,
        ("path", "string", "File path relative to the repository root."),
    ),
    "list_files": _schema(_REPO),
    "search_confluence": _schema(
        ("query", "string", "CQL search query string."),
    ),
    "read_confluence_page": _schema(_PAGE_ID),
    "list_confluence_images": _schema(_PAGE_ID),
    "fetch_confluence_image": _schema(
        _PAGE_ID,
        ("filename", "string", "Image filename as returned by list_confluence_images."),
    ),
    "browse_figma_files": {"type": "object", "properties": {}, "required": []},
    "read_figma_file": _schema(
        ("file_key", "string", "Figma file key from browse_figma_files."),
    ),
    "memory_search": _schema(
        ("query", "string", "Natural-language search query."),
    ),
    "memory_store": _schema(
        ("content", "string", "The fact or information to remember."),
        ("category", "string", "Category label, e.g. 'correction', 'mapping', 'fact'."),
        ("source", "string", "Where this information came from."),
    ),
    "list_pull_requests": _schema(_REPO),
    "get_pull_request": _schema(_REPO, _PR_NUMBER),
    "get_pr_diff": _schema(_REPO, _PR_NUMBER),
    "read_pr_file": _schema(
        _REPO,
        _PR_NUMBER,
        ("path", "string", "File path within the repository to read."),
    ),
    "search_slack": _schema(
        ("query", "string", "Slack search query with optional modifiers."),
    ),
    "read_slack_thread": _schema(
        ("channel", "string", "Slack channel ID."),
        ("thread_ts", "string", "Thread timestamp identifier."),
    ),
    "resolve_slack_link": _schema(
        ("url", "string", "Slack permalink URL to resolve."),
    ),
    "list_slack_channels": {"type": "object", "properties": {}, "required": []},
    "fetch_slack_image": _schema(
        ("file_id", "string", "Slack file ID of the image to fetch."),
    ),
    "fetch_slack_file": _schema(
        ("file_id", "string", "Slack file ID of the file to download."),
        ("save_dir", "string", "Directory to save the file into. Defaults to current directory."),
        required=["file_id"],
    ),
    "fetch_changelog_pr_diff": _schema(_REPO, _PR_NUMBER),
    # Jam.dev tools
    "get_jam_details": _schema(
        ("jam_id", "string", "Jam recording ID (the slug from the jam.dev URL)."),
    ),
    "get_jam_console_logs": _schema(
        ("jam_id", "string", "Jam recording ID."),
        required=["jam_id"],
    ),
    "get_jam_network_requests": _schema(
        ("jam_id", "string", "Jam recording ID."),
        required=["jam_id"],
    ),
    "get_jam_screenshot": _schema(
        ("jam_id", "string", "Jam recording ID."),
    ),
    "get_jam_user_events": _schema(
        ("jam_id", "string", "Jam recording ID."),
    ),
    "get_jam_video_transcript": _schema(
        ("jam_id", "string", "Jam recording ID."),
    ),
    "analyze_jam_video": _schema(
        ("jam_id", "string", "Jam recording ID."),
    ),
    # Grafana tools
    "query_grafana_logs": _schema(
        ("query", "string", "LogQL query string, e.g. '{app=\"zeus\"} |= \"error\"'."),
        required=["query"],
    ),
    "search_grafana_dashboards": _schema(
        ("query", "string", "Search term to find Grafana dashboards."),
    ),
    # Lucid Charts tools
    "search_lucid_documents": _schema(
        ("keywords", "string", "Optional search keywords to filter documents."),
        required=[],
    ),
    "get_lucid_document": _schema(
        ("document_id", "string", "Lucid document ID (from URL or search results)."),
    ),
    "get_lucid_document_pages": _schema(
        ("document_id", "string", "Lucid document ID."),
    ),
    "export_lucid_diagram": _schema(
        ("document_id", "string", "Lucid document ID."),
        ("page_id", "string", "Page ID to export (default: '0_0')."),
        required=["document_id"],
    ),
}

# ── Validation helpers ──────────────────────────────────────────────

_JSON_TYPE_MAP: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
}


def _validate_tool_args(tool_name: str, tool_args: dict) -> str | None:
    """Return an error message if invalid, or None if valid."""
    schema = _TOOL_SCHEMAS.get(tool_name)
    if schema is None:
        valid = ", ".join(sorted(_TOOL_SCHEMAS))
        return f"Unknown tool: '{tool_name}'. Valid tools: {valid}"

    required = schema.get("required", [])
    properties = schema.get("properties", {})

    missing = [r for r in required if r not in tool_args]
    if missing:
        return f"Missing required args for '{tool_name}': {missing}"

    for key, value in tool_args.items():
        if key in properties:
            expected_type = properties[key].get("type")
            py_type = _JSON_TYPE_MAP.get(expected_type)
            if py_type and not isinstance(value, py_type):
                return (
                    f"Arg '{key}' for '{tool_name}' must be {expected_type}, "
                    f"got {type(value).__name__}"
                )

    return None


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
        _TOOL_SCHEMAS["search_code"],
    )
    async def search_code(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_code", args)
        return _tool_result("search_code", result)

    tool_registry["search_code"] = search_code

    @tool(
        "read_file",
        "Read a specific file from a cloned repo, optionally a line range.",
        _TOOL_SCHEMAS["read_file"],
    )
    async def read_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_file", args)
        return _tool_result("read_file", result)

    tool_registry["read_file"] = read_file

    @tool(
        "list_files",
        "List files in a repo directory, optionally filtered by glob pattern.",
        _TOOL_SCHEMAS["list_files"],
    )
    async def list_files(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_files", args)
        return _tool_result("list_files", result)

    tool_registry["list_files"] = list_files

    # ── Confluence tools ──────────────────────────────────────────────

    @tool(
        "search_confluence",
        "Search Confluence pages using CQL. Returns titles, excerpts, and URLs.",
        _TOOL_SCHEMAS["search_confluence"],
    )
    async def search_confluence(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_confluence", args)
        return _tool_result("search_confluence", result)

    tool_registry["search_confluence"] = search_confluence

    @tool(
        "read_confluence_page",
        "Read a Confluence page by ID. Returns the page content as plain text.",
        _TOOL_SCHEMAS["read_confluence_page"],
    )
    async def read_confluence_page(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_confluence_page", args)
        return _tool_result("read_confluence_page", result)

    tool_registry["read_confluence_page"] = read_confluence_page

    @tool(
        "list_confluence_images",
        (
            "List images on a Confluence page (attachments + external). "
            "Returns filenames, types, and sizes. Use after read_confluence_page "
            "shows [Image: ...] placeholders."
        ),
        _TOOL_SCHEMAS["list_confluence_images"],
    )
    async def list_confluence_images(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_confluence_images", args)
        return _tool_result("list_confluence_images", result)

    tool_registry["list_confluence_images"] = list_confluence_images

    @tool(
        "fetch_confluence_image",
        (
            "Fetch a single image from a Confluence page for visual analysis. "
            "Use when you need to understand diagrams, screenshots, or charts."
        ),
        _TOOL_SCHEMAS["fetch_confluence_image"],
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
        _TOOL_SCHEMAS["browse_figma_files"],
    )
    async def browse_figma_files(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("browse_figma_files", args)
        return _tool_result("browse_figma_files", result)

    tool_registry["browse_figma_files"] = browse_figma_files

    @tool(
        "read_figma_file",
        (
            "Read a Figma file's structure. Default depth=2 gives pages and "
            "top-level frames. To drill into a specific section, call again "
            "with that node_id and a higher depth."
        ),
        _TOOL_SCHEMAS["read_figma_file"],
    )
    async def read_figma_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_figma_file", args)
        return _tool_result("read_figma_file", result)

    tool_registry["read_figma_file"] = read_figma_file

    # ── Memory tools ──────────────────────────────────────────────────

    @tool(
        "memory_search",
        "Search Strike's memory for previously learned facts, corrections, and mappings.",
        _TOOL_SCHEMAS["memory_search"],
    )
    async def memory_search(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("memory_search", args)
        return _tool_result("memory_search", result)

    tool_registry["memory_search"] = memory_search

    @tool(
        "memory_store",
        "Store a fact, correction, or mapping in Strike's memory for future use.",
        _TOOL_SCHEMAS["memory_store"],
    )
    async def memory_store(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("memory_store", args)
        return _tool_result("memory_store", result)

    tool_registry["memory_store"] = memory_store

    # ── GitHub PR tools ───────────────────────────────────────────────

    @tool(
        "list_pull_requests",
        (
            "List open pull requests in a GitHub repo, optionally filtered by keyword. "
            "Use this to discover in-progress work when code search on main branch "
            "finds nothing relevant."
        ),
        _TOOL_SCHEMAS["list_pull_requests"],
    )
    async def list_pull_requests(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_pull_requests", args)
        return _tool_result("list_pull_requests", result)

    tool_registry["list_pull_requests"] = list_pull_requests

    @tool(
        "get_pull_request",
        "Get details of a specific pull request: title, description, author, labels, and change stats.",
        _TOOL_SCHEMAS["get_pull_request"],
    )
    async def get_pull_request(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_pull_request", args)
        return _tool_result("get_pull_request", result)

    tool_registry["get_pull_request"] = get_pull_request

    @tool(
        "get_pr_diff",
        "Get the file-level diff for a pull request. Use path_filter to narrow to relevant files.",
        _TOOL_SCHEMAS["get_pr_diff"],
    )
    async def get_pr_diff(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_pr_diff", args)
        return _tool_result("get_pr_diff", result)

    tool_registry["get_pr_diff"] = get_pr_diff

    @tool(
        "read_pr_file",
        "Read a full file from a PR's head branch. Use after get_pr_diff to read specific files of interest.",
        _TOOL_SCHEMAS["read_pr_file"],
    )
    async def read_pr_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_pr_file", args)
        return _tool_result("read_pr_file", result)

    tool_registry["read_pr_file"] = read_pr_file

    # ── Slack context tools ──────────────────────────────────────────

    @tool(
        "search_slack",
        (
            "Search Slack workspace messages. Supports modifiers: "
            "in:#channel, from:@user, before:, after:, is:thread, has:link."
        ),
        _TOOL_SCHEMAS["search_slack"],
    )
    async def search_slack(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_slack", args)
        return _tool_result("search_slack", result)

    tool_registry["search_slack"] = search_slack

    @tool(
        "read_slack_thread",
        (
            "Read a Slack thread. Returns verbatim messages for short threads, "
            "or a context-aware summary for longer ones."
        ),
        _TOOL_SCHEMAS["read_slack_thread"],
    )
    async def read_slack_thread(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("read_slack_thread", args)
        return _tool_result("read_slack_thread", result)

    tool_registry["read_slack_thread"] = read_slack_thread

    @tool(
        "resolve_slack_link",
        "Resolve a Slack permalink URL to its message content and thread context.",
        _TOOL_SCHEMAS["resolve_slack_link"],
    )
    async def resolve_slack_link(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("resolve_slack_link", args)
        return _tool_result("resolve_slack_link", result)

    tool_registry["resolve_slack_link"] = resolve_slack_link

    @tool(
        "list_slack_channels",
        "List pre-configured Slack channels with descriptions and keywords.",
        _TOOL_SCHEMAS["list_slack_channels"],
    )
    async def list_slack_channels(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("list_slack_channels", args)
        return _tool_result("list_slack_channels", result)

    tool_registry["list_slack_channels"] = list_slack_channels

    @tool(
        "fetch_slack_image",
        "Fetch a Slack image by file ID for visual analysis.",
        _TOOL_SCHEMAS["fetch_slack_image"],
    )
    async def fetch_slack_image(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("fetch_slack_image", args)
        if isinstance(result, list):
            return {"content": result}
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["fetch_slack_image"] = fetch_slack_image

    @tool(
        "fetch_slack_file",
        "Download any Slack file and save it to the worktree. Returns the saved file path.",
        _TOOL_SCHEMAS["fetch_slack_file"],
    )
    async def fetch_slack_file(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("fetch_slack_file", args)
        return _tool_result("fetch_slack_file", result)

    tool_registry["fetch_slack_file"] = fetch_slack_file

    # ── Changelog tools ──────────────────────────────────────────────

    @tool(
        "fetch_changelog_pr_diff",
        (
            "Fetch the diff for a merged PR. Optionally filter by monorepo "
            "app paths. Use when the triage flagged a PR as needing deeper "
            "analysis, or when the PR title/description is unclear."
        ),
        _TOOL_SCHEMAS["fetch_changelog_pr_diff"],
    )
    async def fetch_changelog_pr_diff(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("fetch_changelog_pr_diff", args)
        return _tool_result("fetch_changelog_pr_diff", result)

    tool_registry["fetch_changelog_pr_diff"] = fetch_changelog_pr_diff

    # ── Jam.dev tools ────────────────────────────────────────────────

    @tool(
        "get_jam_details",
        "Get an overview of a Jam.dev recording — reporter, description, and context.",
        _TOOL_SCHEMAS["get_jam_details"],
    )
    async def get_jam_details(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_jam_details", args)
        return _tool_result("get_jam_details", result)

    tool_registry["get_jam_details"] = get_jam_details

    @tool(
        "get_jam_console_logs",
        "Get browser console logs from a Jam recording. Optionally filter by level (error, warn, info).",
        _TOOL_SCHEMAS["get_jam_console_logs"],
    )
    async def get_jam_console_logs(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_jam_console_logs", args)
        return _tool_result("get_jam_console_logs", result)

    tool_registry["get_jam_console_logs"] = get_jam_console_logs

    @tool(
        "get_jam_network_requests",
        "Get network requests from a Jam recording. Optionally filter by HTTP status code.",
        _TOOL_SCHEMAS["get_jam_network_requests"],
    )
    async def get_jam_network_requests(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_jam_network_requests", args)
        return _tool_result("get_jam_network_requests", result)

    tool_registry["get_jam_network_requests"] = get_jam_network_requests

    @tool(
        "get_jam_screenshot",
        "Get a screenshot from a Jam recording for visual analysis of the bug state.",
        _TOOL_SCHEMAS["get_jam_screenshot"],
    )
    async def get_jam_screenshot(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_jam_screenshot", args)
        if isinstance(result, list):
            return {"content": result}
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["get_jam_screenshot"] = get_jam_screenshot

    @tool(
        "get_jam_user_events",
        "Get user interaction events (clicks, inputs, navigations) from a Jam recording.",
        _TOOL_SCHEMAS["get_jam_user_events"],
    )
    async def get_jam_user_events(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_jam_user_events", args)
        return _tool_result("get_jam_user_events", result)

    tool_registry["get_jam_user_events"] = get_jam_user_events

    @tool(
        "get_jam_video_transcript",
        "Get the video transcript from a Jam recording.",
        _TOOL_SCHEMAS["get_jam_video_transcript"],
    )
    async def get_jam_video_transcript(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_jam_video_transcript", args)
        return _tool_result("get_jam_video_transcript", result)

    tool_registry["get_jam_video_transcript"] = get_jam_video_transcript

    @tool(
        "analyze_jam_video",
        "Get AI-powered analysis of a Jam recording video — summarizes what happened visually.",
        _TOOL_SCHEMAS["analyze_jam_video"],
    )
    async def analyze_jam_video(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("analyze_jam_video", args)
        return _tool_result("analyze_jam_video", result)

    tool_registry["analyze_jam_video"] = analyze_jam_video

    # ── Grafana tools ────────────────────────────────────────────────

    @tool(
        "query_grafana_logs",
        (
            "Query backend logs via Grafana Loki. Use LogQL syntax. "
            "Useful for finding server-side errors related to a frontend bug."
        ),
        _TOOL_SCHEMAS["query_grafana_logs"],
    )
    async def query_grafana_logs(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("query_grafana_logs", args)
        return _tool_result("query_grafana_logs", result)

    tool_registry["query_grafana_logs"] = query_grafana_logs

    @tool(
        "search_grafana_dashboards",
        "Search Grafana dashboards by keyword to find relevant monitoring views.",
        _TOOL_SCHEMAS["search_grafana_dashboards"],
    )
    async def search_grafana_dashboards(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_grafana_dashboards", args)
        return _tool_result("search_grafana_dashboards", result)

    tool_registry["search_grafana_dashboards"] = search_grafana_dashboards

    # ── Lucid Charts tools ──────────────────────────────────────────

    @tool(
        "search_lucid_documents",
        "Search Lucid Charts documents by keyword. Returns titles, IDs, and edit URLs.",
        _TOOL_SCHEMAS["search_lucid_documents"],
    )
    async def search_lucid_documents(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("search_lucid_documents", args)
        return _tool_result("search_lucid_documents", result)

    tool_registry["search_lucid_documents"] = search_lucid_documents

    @tool(
        "get_lucid_document",
        "Get metadata for a Lucid document — title, owner, page count, dates, and URLs.",
        _TOOL_SCHEMAS["get_lucid_document"],
    )
    async def get_lucid_document(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_lucid_document", args)
        return _tool_result("get_lucid_document", result)

    tool_registry["get_lucid_document"] = get_lucid_document

    @tool(
        "get_lucid_document_pages",
        "List all pages in a Lucid document with their IDs and titles.",
        _TOOL_SCHEMAS["get_lucid_document_pages"],
    )
    async def get_lucid_document_pages(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("get_lucid_document_pages", args)
        return _tool_result("get_lucid_document_pages", result)

    tool_registry["get_lucid_document_pages"] = get_lucid_document_pages

    @tool(
        "export_lucid_diagram",
        "Export a Lucid diagram page as PNG for visual analysis of architecture diagrams and flowcharts.",
        _TOOL_SCHEMAS["export_lucid_diagram"],
    )
    async def export_lucid_diagram(args: dict[str, Any]) -> dict[str, Any]:
        result = await dispatcher.dispatch("export_lucid_diagram", args)
        if isinstance(result, list):
            return {"content": result}
        return {"content": [{"type": "text", "text": result}]}

    tool_registry["export_lucid_diagram"] = export_lucid_diagram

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
            return _text_result(f"Worktree created at {path}. Work in this directory.")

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
            return _text_result(f"PR created: {pr_url}")

        tool_registry["commit_and_pr"] = commit_and_pr

    # ── RLM large-result processing tool (always active) ───────────

    _rlm_reader = RLMReader()

    @tool(
        "process_large_result",
        (
            "Extract focused answers from large tool outputs that were persisted to disk. "
            "Use when a tool returned a truncated preview with a result_id."
        ),
        _schema(
            ("result_id", "string", "The result_id from a truncated tool output."),
            ("query", "string", "What to extract from the full output."),
        ),
    )
    async def process_large_result(args: dict[str, Any]) -> dict[str, Any]:
        text = load_result(args["result_id"])
        if not text:
            return _text_result(f"Result '{args['result_id']}' not found on disk.")
        answer = await _rlm_reader.process(text, args["query"])
        return _text_result(answer)

    # ── Ask-user-question tool (always active) ─────────────────────

    _ASK_SCHEMA = {
        "type": "object",
        "properties": {
            "questions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "question": {
                            "type": "string",
                            "description": "The question to ask the user.",
                        },
                        "header": {
                            "type": "string",
                            "description": "Short label (max 12 chars) displayed as a chip, e.g. 'Auth method'.",
                        },
                        "options": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "label": {
                                        "type": "string",
                                        "description": "Display text for this option (1-5 words).",
                                    },
                                    "description": {
                                        "type": "string",
                                        "description": "Explanation of this option.",
                                    },
                                },
                                "required": ["label", "description"],
                            },
                            "description": "2-4 options. An 'Other' option is always added automatically.",
                        },
                        "multiSelect": {
                            "type": "boolean",
                            "description": "Allow multiple selections. Default false.",
                            "default": False,
                        },
                    },
                    "required": ["question", "header", "options"],
                },
                "description": "1-4 questions to ask the user.",
            },
        },
        "required": ["questions"],
    }

    @tool(
        "ask_user_question",
        (
            "Ask the user clarifying questions via interactive Slack UI. "
            "Use this when you need to clarify requirements, get decisions "
            "on implementation choices, or gather user preferences. "
            "Returns the user's answers as JSON."
        ),
        _ASK_SCHEMA,
    )
    async def ask_user_question(args: dict[str, Any]) -> dict[str, Any]:
        import json
        import logging

        from strike.handlers.question_blocks import build_question_preview_blocks
        from strike.handlers.question_registry import QuestionRegistry

        _log = logging.getLogger("strike.mcp.ask_user_question")

        thread_ts = current_thread_ts.get()
        slack_ctx = current_slack_context.get()

        if slack_ctx is None:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": "Error: No Slack context available. Cannot post questions.",
                    }
                ]
            }

        questions = args.get("questions", [])
        if not questions:
            return {
                "content": [{"type": "text", "text": "Error: No questions provided."}]
            }

        # Register PQ early so the button handler can find it immediately
        registry = QuestionRegistry.get_instance()
        pq = registry.register(
            thread_ts=thread_ts,
            questions=questions,
            channel=slack_ctx.channel,
        )

        # Build and post preview message with modal trigger button
        blocks = build_question_preview_blocks(questions, thread_ts)
        try:
            resp = await slack_ctx.client.chat_postMessage(
                channel=slack_ctx.channel,
                thread_ts=thread_ts,
                text="I have some questions for you:",
                blocks=blocks,
            )
            message_ts = resp["ts"]
            pq.message_ts = message_ts
        except Exception as exc:
            _log.error("Failed to post question message: %s", exc)
            registry.remove(thread_ts)
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"Error posting question to Slack: {exc}",
                    }
                ]
            }
        registry.schedule_reminder(
            thread_ts=thread_ts,
            channel=slack_ctx.channel,
            client=slack_ctx.client,
        )

        pq = await registry.wait_for_answer(thread_ts, timeout=600)

        if pq is None:
            # Timeout — update message to show expired
            try:
                await slack_ctx.client.chat_update(
                    channel=slack_ctx.channel,
                    ts=message_ts,
                    text="Questions expired (no response).",
                    blocks=[
                        {
                            "type": "section",
                            "text": {
                                "type": "mrkdwn",
                                "text": ":hourglass: *Questions expired* — no response within 10 minutes.",
                            },
                        }
                    ],
                )
            except Exception:
                pass
            return {
                "content": [
                    {
                        "type": "text",
                        "text": "The user did not respond within the timeout period. Continue with your best judgment or try a different approach.",
                    }
                ]
            }

        if pq.skipped:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": "The user skipped the questions. Continue with your best judgment.",
                    }
                ]
            }

        return {
            "content": [
                {"type": "text", "text": json.dumps(pq.answers, indent=2)},
            ]
        }

    # ── Assemble server ──────────────────────────────────────────────

    all_tools = [fn for name, fn in tool_registry.items() if _is_active(name)]
    # Always-available tools regardless of tool_sets
    all_tools.append(process_large_result)
    all_tools.append(ask_user_question)

    return create_sdk_mcp_server(
        name="strike-tools",
        version="1.0.0",
        tools=all_tools,
    )
