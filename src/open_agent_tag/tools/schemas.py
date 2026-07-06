"""Tool schemas, descriptions, validation, and catalog builder.

Centralizes all tool metadata so the MCP server (call_tool / list_tools)
and the prompt builder can reference a single source of truth.
"""

from __future__ import annotations

from typing import Any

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


# ── Tool group definitions ───────────────────────────────────────────

_TOOL_GROUPS: dict[str, set[str]] = {
    "code": {"search_code", "read_file", "list_files"},
    "confluence": {
        "search_confluence",
        "read_confluence_page",
        "list_confluence_images",
        "fetch_confluence_image",
    },
    "figma": {"browse_figma_files", "read_figma_file"},
    "memory": {"memory_search", "memory_store"},
    "github": {
        "list_pull_requests",
        "get_pull_request",
        "get_pr_diff",
        "read_pr_file",
        "get_pr_files_list",
        "post_pr_review",
        "get_pr_review_comments",
        "reply_to_pr_comment",
        "register_pr_review",
    },
    "slack": {
        "search_slack",
        "read_slack_thread",
        "resolve_slack_link",
        "list_slack_channels",
        "fetch_slack_image",
        "fetch_slack_file",
    },
    "changelog": {"fetch_changelog_pr_diff"},
    "jam": {
        "get_jam_details",
        "get_jam_console_logs",
        "get_jam_network_requests",
        "get_jam_screenshot",
        "get_jam_user_events",
        "get_jam_video_transcript",
        "analyze_jam_video",
    },
    "grafana": {
        "query_grafana_logs",
        "search_grafana_dashboards",
    },
    "lucid": {
        "export_lucid_diagram",
        "lucid_mcp_call",
        "list_lucid_tools",
    },
    "worktree": {"create_worktree", "git_commit", "git_create_pr", "git_pull", "git_merge", "git_status"},
    "review": {
        "create_review_worktree",
        "cleanup_review_worktree",
        "get_diff_tree",
        "get_diff_tree_detail",
        "run_lint",
        "get_pr_ci_status",
    },
}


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
    "get_pr_files_list": _schema(_REPO, _PR_NUMBER),
    "post_pr_review": _schema(
        _REPO,
        _PR_NUMBER,
        ("body", "string", "Review summary text (markdown)."),
        ("comments", "array", "Array of inline comments, each with: path, line, body. Optional: side, start_line."),
    ),
    "get_pr_review_comments": _schema(_REPO, _PR_NUMBER),
    "reply_to_pr_comment": _schema(
        _REPO,
        _PR_NUMBER,
        ("comment_id", "integer", "ID of the review comment to reply to."),
        ("body", "string", "Reply text."),
    ),
    "register_pr_review": _schema(_REPO, _PR_NUMBER),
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
        ("query", "string", 'LogQL query string, e.g. \'{app="backend"} |= "error"\'.'),
        required=["query"],
    ),
    "search_grafana_dashboards": _schema(
        ("query", "string", "Search term to find Grafana dashboards."),
    ),
    # Lucid Charts tools
    "export_lucid_diagram": _schema(
        ("document_id", "string", "Lucid document ID."),
        ("page_id", "string", "Page ID to export (default: '0_0')."),
        required=["document_id"],
    ),
    "lucid_mcp_call": _schema(
        ("tool_name", "string", "Name of the Lucid MCP tool to call (use list_lucid_tools to see available tools)."),
        ("arguments", "object", "Arguments to pass to the Lucid MCP tool."),
        required=["tool_name"],
    ),
    "list_lucid_tools": _schema(required=[]),
    # Worktree & Git tools
    "create_worktree": _schema(_REPO),
    "git_commit": _schema(
        ("worktree_path", "string", "Absolute path to the git worktree directory."),
        ("commit_message", "string", "Git commit message summarising the changes."),
    ),
    "git_create_pr": _schema(
        ("worktree_path", "string", "Absolute path to the git worktree directory."),
        ("pr_title", "string", "Title for the pull request."),
        ("pr_body", "string", "Markdown body / description for the pull request."),
        ("base", "string", "Base branch for the PR (default: main)."),
        ("draft", "boolean", "Whether to create a draft PR."),
        required=["worktree_path", "pr_title", "pr_body"],
    ),
    "git_pull": _schema(
        ("worktree_path", "string", "Absolute path to the git worktree directory."),
    ),
    "git_merge": _schema(
        ("worktree_path", "string", "Absolute path to the git worktree directory."),
        ("source_branch", "string", "The branch to merge INTO the current branch (e.g., 'main')."),
        ("commit_message", "string", "Optional merge commit message. GitHub auto-generates one if omitted."),
        required=["worktree_path", "source_branch"],
    ),
    "git_status": _schema(
        ("worktree_path", "string", "Absolute path to the git worktree directory."),
    ),
    # Review tools
    "create_review_worktree": _schema(_REPO, _PR_NUMBER),
    "cleanup_review_worktree": _schema(_REPO, _PR_NUMBER),
    "get_diff_tree": _schema(
        ("worktree_path", "string", "Absolute path to the review worktree."),
    ),
    "get_diff_tree_detail": _schema(
        ("worktree_path", "string", "Absolute path to the review worktree."),
        ("file_path", "string", "Specific file to get hunk-level detail for. Omit for all files."),
        required=["worktree_path"],
    ),
    "run_lint": _schema(
        _REPO,
        ("worktree_path", "string", "Absolute path to the review worktree."),
    ),
    "get_pr_ci_status": _schema(_REPO, _PR_NUMBER),
}


# ── Tool descriptions (for catalog) ─────────────────────────────────

_TOOL_DESCRIPTIONS: dict[str, str] = {
    "search_code": "Search across cloned repos using grep. Returns matching lines with file paths and line numbers.",
    "read_file": "Read a specific file from a cloned repo, optionally a line range.",
    "list_files": "List files in a repo directory, optionally filtered by glob pattern.",
    "search_confluence": "Search Confluence pages using CQL. Returns titles, excerpts, and URLs.",
    "read_confluence_page": "Read a Confluence page by ID. Returns the page content as plain text.",
    "list_confluence_images": "List images on a Confluence page (attachments + external).",
    "fetch_confluence_image": "Fetch a single image from a Confluence page for visual analysis.",
    "browse_figma_files": "List all Figma files as a compact list (name, key, project, date).",
    "read_figma_file": "Read a Figma file's structure. Default depth=2.",
    "memory_search": "Search Open Agent Tag's memory for previously learned facts, corrections, and mappings.",
    "memory_store": "Store a fact, correction, or mapping in Open Agent Tag's memory for future use.",
    "list_pull_requests": "List open pull requests in a GitHub repo.",
    "get_pull_request": "Get details of a specific pull request.",
    "get_pr_diff": "Get the file-level diff for a pull request.",
    "read_pr_file": "Read a full file from a PR's head branch.",
    "get_pr_files_list": "Get the structured file list for a PR (filenames, status, additions, deletions).",
    "post_pr_review": "Post a PR review with inline comments to GitHub.",
    "get_pr_review_comments": "Fetch all review comments on a PR.",
    "reply_to_pr_comment": "Reply to a specific PR review comment.",
    "register_pr_review": "Register a PR review in Open Agent Tag's database so it appears in the PR Reviews UI. Call this before starting a PR review.",
    "search_slack": "Search Slack workspace messages. Supports modifiers: in:#channel, from:@user, before:, after:.",
    "read_slack_thread": "Read a Slack thread. Returns verbatim messages or summary.",
    "resolve_slack_link": "Resolve a Slack permalink URL to its message content and thread context.",
    "list_slack_channels": "List pre-configured Slack channels with descriptions and keywords.",
    "fetch_slack_image": "Fetch a Slack image by file ID for visual analysis.",
    "fetch_slack_file": "Download any Slack file and save it to the worktree.",
    "fetch_changelog_pr_diff": "Fetch the diff for a merged PR, optionally filtered by monorepo app paths.",
    "get_jam_details": "Get an overview of a Jam.dev recording — reporter, description, and context.",
    "get_jam_console_logs": "Get browser console logs from a Jam recording.",
    "get_jam_network_requests": "Get network requests from a Jam recording.",
    "get_jam_screenshot": "Get a screenshot from a Jam recording for visual analysis.",
    "get_jam_user_events": "Get user interaction events from a Jam recording.",
    "get_jam_video_transcript": "Get the video transcript from a Jam recording.",
    "analyze_jam_video": "Get AI-powered analysis of a Jam recording video.",
    "query_grafana_logs": "Query backend logs via Grafana Loki using LogQL syntax.",
    "search_grafana_dashboards": "Search Grafana dashboards by keyword.",
    "export_lucid_diagram": "Export a Lucid diagram page as PNG for visual analysis.",
    "lucid_mcp_call": "Call a Lucid MCP tool (create diagram, edit document, search, summarize, share). Use list_lucid_tools first to see available tools.",
    "list_lucid_tools": "List all available Lucid MCP tools with descriptions.",
    "create_worktree": "Create an isolated git worktree for making code changes.",
    "git_commit": "Commit all changes via the GitHub API (commits are GPG-signed/verified).",
    "git_create_pr": "Create a pull request via the GitHub API.",
    "git_pull": "Fetch and merge latest changes from the remote branch.",
    "git_merge": "Merge another branch (e.g. main) into the current branch via the GitHub API. Produces a verified, bot-authored merge commit. Use this instead of `git rebase` to bring a branch up to date.",
    "git_status": "Show the working tree status (modified, added, deleted files).",
    "create_review_worktree": "Create a local worktree checked out to a PR's branch for deep code review.",
    "cleanup_review_worktree": "Remove a review worktree after the review is complete.",
    "get_diff_tree": "Get a file-level diff summary (paths, languages, additions/deletions) from the review worktree.",
    "get_diff_tree_detail": "Get hunk-level diff detail for a specific file (or all files) from the review worktree.",
    "run_lint": "Run configured lint commands for the repo on the review worktree.",
    "get_pr_ci_status": "Fetch GitHub Actions CI check run results for a PR (pass/fail + failure annotations).",
}


# ── Image tools (return image content blocks instead of text) ────────

_IMAGE_TOOLS: set[str] = {
    "fetch_confluence_image",
    "fetch_slack_image",
    "get_jam_screenshot",
    "export_lucid_diagram",
    "analyze_jam_video",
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


# ── Catalog builder ─────────────────────────────────────────────────


def build_tool_catalog(active: set[str] | None = None) -> str:
    """Build a compact text catalog of available tools for the system prompt.

    Args:
        active: Set of tool names that are active. None = all tools.

    Returns:
        Multi-line text listing each tool with its description and parameters.
    """
    lines: list[str] = []
    lines.append("## Available Tools")
    lines.append("")
    lines.append("Use `call_tool(tool_name, arguments)` to invoke any tool below.")
    lines.append("Use `list_tools()` to see this catalog at any time.")
    lines.append("")

    # Group tools by category for readability
    for group_name, tool_names in sorted(_TOOL_GROUPS.items()):
        group_tools = sorted(tool_names)
        if active is not None:
            group_tools = [t for t in group_tools if t in active]
        if not group_tools:
            continue

        lines.append(f"### {group_name}")
        for tool_name in group_tools:
            desc = _TOOL_DESCRIPTIONS.get(tool_name, "")
            schema = _TOOL_SCHEMAS.get(tool_name, {})
            props = schema.get("properties", {})
            req = set(schema.get("required", []))

            params = []
            for pname, pdef in props.items():
                marker = "" if pname in req else "?"
                params.append(f"{pname}{marker}: {pdef.get('type', 'string')}")

            param_str = f"({', '.join(params)})" if params else "()"
            lines.append(f"- **{tool_name}**{param_str} — {desc}")

        lines.append("")

    return "\n".join(lines)
