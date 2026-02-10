"""Tool schemas and dispatch for the agent."""

from __future__ import annotations

import logging
import time
from typing import Any

from strike.telemetry import get_instruments

log = logging.getLogger("strike.tools")

# ── Tool Schemas (Claude tool_use format) ─────────────────────────────

TOOL_SCHEMAS: list[dict[str, Any]] = [
    # Code tools
    {
        "name": "search_code",
        "description": "Search across cloned repos using grep. Returns matching lines with file paths and line numbers.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Regex pattern to search for",
                },
                "repo": {
                    "type": "string",
                    "description": "Optional: limit search to a specific repo name",
                },
                "file_glob": {
                    "type": "string",
                    "description": "Optional: glob pattern to filter files (e.g. '*.py', '*.ts')",
                },
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "read_file",
        "description": "Read a specific file from a cloned repo, optionally a line range.",
        "input_schema": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Repository name",
                },
                "path": {
                    "type": "string",
                    "description": "File path relative to repo root",
                },
                "start_line": {
                    "type": "integer",
                    "description": "Optional: first line to read (1-based)",
                },
                "end_line": {
                    "type": "integer",
                    "description": "Optional: last line to read (1-based)",
                },
            },
            "required": ["repo", "path"],
        },
    },
    {
        "name": "list_files",
        "description": "List files in a repo directory, optionally filtered by glob pattern.",
        "input_schema": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Repository name",
                },
                "path": {
                    "type": "string",
                    "description": "Optional: directory path relative to repo root",
                },
                "glob_pattern": {
                    "type": "string",
                    "description": "Optional: glob pattern to filter (e.g. '**/*.py')",
                },
            },
            "required": ["repo"],
        },
    },
    # Confluence tools
    {
        "name": "search_confluence",
        "description": "Search Confluence pages using CQL. Returns titles, excerpts, and URLs.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query text",
                },
                "space": {
                    "type": "string",
                    "description": "Optional: Confluence space key to limit search",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results to return (default 10)",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_confluence_page",
        "description": "Read a Confluence page by ID. Returns the page content as plain text.",
        "input_schema": {
            "type": "object",
            "properties": {
                "page_id": {
                    "type": "string",
                    "description": "Confluence page ID",
                },
            },
            "required": ["page_id"],
        },
    },
    {
        "name": "list_confluence_images",
        "description": (
            "List images on a Confluence page (attachments + external). "
            "Returns filenames, types, and sizes. Use after read_confluence_page "
            "shows [Image: ...] placeholders."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "page_id": {
                    "type": "string",
                    "description": "Confluence page ID",
                },
            },
            "required": ["page_id"],
        },
    },
    {
        "name": "fetch_confluence_image",
        "description": (
            "Fetch a single image from a Confluence page for visual analysis. "
            "Use when you need to understand diagrams, screenshots, or charts."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "page_id": {
                    "type": "string",
                    "description": "Confluence page ID",
                },
                "filename": {
                    "type": "string",
                    "description": "Image filename from [Image: ...] placeholders or list_confluence_images",
                },
            },
            "required": ["page_id", "filename"],
        },
    },
    # Figma tools
    {
        "name": "list_figma_projects",
        "description": "List all Figma projects in the team. Call this first to discover available projects before searching.",
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "search_figma",
        "description": "Search Figma files by name across team projects. Use project_id to narrow search to a specific project.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query (matched against file/component names)",
                },
                "project_id": {
                    "type": "string",
                    "description": "Optional: limit to a specific Figma project ID",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_figma_file",
        "description": "Read a Figma file's structure, optionally a specific node and its comments.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_key": {
                    "type": "string",
                    "description": "Figma file key (from URL)",
                },
                "node_id": {
                    "type": "string",
                    "description": "Optional: specific node ID to focus on",
                },
                "include_comments": {
                    "type": "boolean",
                    "description": "Whether to include file comments (default true)",
                },
            },
            "required": ["file_key"],
        },
    },
    # Memory tools
    {
        "name": "memory_search",
        "description": "Search Strike's memory for previously learned facts, corrections, and mappings.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results (default 5)",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "memory_store",
        "description": "Store a fact, correction, or mapping in Strike's memory for future use.",
        "input_schema": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "The fact/correction/mapping to remember. Keep it concise and token-efficient.",
                },
                "category": {
                    "type": "string",
                    "enum": ["correction", "mapping", "faq", "context"],
                    "description": "Category of the memory",
                },
                "source": {
                    "type": "string",
                    "enum": ["github", "confluence", "figma"],
                    "description": "Which data source this relates to",
                },
                "related_query": {
                    "type": "string",
                    "description": "Optional: the user query that triggered this memory",
                },
            },
            "required": ["content", "category", "source"],
        },
    },
    # Pull Request tools
    {
        "name": "list_pull_requests",
        "description": (
            "List open pull requests in a GitHub repo, optionally filtered by keyword. "
            "Use this to discover in-progress work when code search on main branch finds nothing relevant."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Repository name (e.g. 'Zeus')",
                },
                "keyword": {
                    "type": "string",
                    "description": "Optional: filter PRs by keyword in title or body",
                },
            },
            "required": ["repo"],
        },
    },
    {
        "name": "get_pull_request",
        "description": "Get details of a specific pull request: title, description, author, labels, and change stats.",
        "input_schema": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Repository name",
                },
                "pr_number": {
                    "type": "integer",
                    "description": "Pull request number",
                },
            },
            "required": ["repo", "pr_number"],
        },
    },
    {
        "name": "get_pr_diff",
        "description": "Get the file-level diff for a pull request. Use path_filter to narrow to relevant files.",
        "input_schema": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Repository name",
                },
                "pr_number": {
                    "type": "integer",
                    "description": "Pull request number",
                },
                "path_filter": {
                    "type": "string",
                    "description": "Optional: filter files by path substring (e.g. 'suprsend')",
                },
            },
            "required": ["repo", "pr_number"],
        },
    },
    {
        "name": "read_pr_file",
        "description": "Read a full file from a PR's head branch. Use after get_pr_diff to read specific files of interest.",
        "input_schema": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Repository name",
                },
                "pr_number": {
                    "type": "integer",
                    "description": "Pull request number",
                },
                "path": {
                    "type": "string",
                    "description": "File path relative to repo root",
                },
            },
            "required": ["repo", "pr_number", "path"],
        },
    },
]


class ToolDispatcher:
    """Routes tool calls to the appropriate service."""

    def __init__(self, *, repo_manager, confluence_client, figma_client, memory, github_client=None):
        self._repo_manager = repo_manager
        self._confluence = confluence_client
        self._figma = figma_client
        self._memory = memory
        self._github = github_client

    async def dispatch(self, tool_name: str, tool_input: dict[str, Any]) -> str | list[dict]:
        instruments = get_instruments()
        attrs = {"tool_name": tool_name}

        if instruments["tool_calls"]:
            instruments["tool_calls"].add(1, attrs)

        start = time.monotonic()
        try:
            handler = getattr(self, f"_handle_{tool_name}", None)
            if not handler:
                return f"Unknown tool: {tool_name}"
            return await handler(tool_input)
        except Exception as e:
            log.exception("Tool %s failed", tool_name)
            return f"Error executing {tool_name}: {e}"
        finally:
            if instruments["tool_duration"]:
                elapsed_ms = (time.monotonic() - start) * 1000
                instruments["tool_duration"].record(elapsed_ms, attrs)

    # ── Code tools ────────────────────────────────────────────────────

    async def _handle_search_code(self, inp: dict) -> str:
        return await self._repo_manager.search(
            pattern=inp["pattern"],
            repo=inp.get("repo"),
            file_glob=inp.get("file_glob"),
        )

    async def _handle_read_file(self, inp: dict) -> str:
        return await self._repo_manager.read_file(
            repo=inp["repo"],
            path=inp["path"],
            start_line=inp.get("start_line"),
            end_line=inp.get("end_line"),
        )

    async def _handle_list_files(self, inp: dict) -> str:
        return await self._repo_manager.list_files(
            repo=inp["repo"],
            path=inp.get("path"),
            glob_pattern=inp.get("glob_pattern"),
        )

    # ── Confluence tools ──────────────────────────────────────────────

    async def _handle_search_confluence(self, inp: dict) -> str:
        return await self._confluence.search(
            query=inp["query"],
            space=inp.get("space"),
            limit=inp.get("limit", 10),
        )

    async def _handle_read_confluence_page(self, inp: dict) -> str:
        return await self._confluence.read_page(page_id=inp["page_id"])

    async def _handle_list_confluence_images(self, inp: dict) -> str:
        return await self._confluence.list_confluence_images(page_id=inp["page_id"])

    async def _handle_fetch_confluence_image(self, inp: dict) -> list[dict]:
        return await self._confluence.fetch_confluence_image(
            page_id=inp["page_id"], filename=inp["filename"]
        )

    # ── Figma tools ───────────────────────────────────────────────────

    async def _handle_list_figma_projects(self, inp: dict) -> str:
        return await self._figma.list_projects()

    async def _handle_search_figma(self, inp: dict) -> str:
        return await self._figma.search(
            query=inp["query"],
            project_id=inp.get("project_id"),
        )

    async def _handle_read_figma_file(self, inp: dict) -> str:
        return await self._figma.read_file(
            file_key=inp["file_key"],
            node_id=inp.get("node_id"),
            include_comments=inp.get("include_comments", True),
        )

    # ── Memory tools ──────────────────────────────────────────────────

    async def _handle_memory_search(self, inp: dict) -> str:
        return await self._memory.search(
            query=inp["query"],
            limit=inp.get("limit", 5),
        )

    async def _handle_memory_store(self, inp: dict) -> str:
        return await self._memory.store(
            content=inp["content"],
            category=inp["category"],
            source=inp["source"],
            related_query=inp.get("related_query"),
        )

    # ── Pull Request tools ────────────────────────────────────────────

    async def _handle_list_pull_requests(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GITHUB_TOKEN is not configured."
        return await self._github.list_open_prs(
            repo=inp["repo"],
            keyword=inp.get("keyword"),
        )

    async def _handle_get_pull_request(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GITHUB_TOKEN is not configured."
        return await self._github.get_pr(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
        )

    async def _handle_get_pr_diff(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GITHUB_TOKEN is not configured."
        return await self._github.get_pr_diff(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
            path_filter=inp.get("path_filter"),
        )

    async def _handle_read_pr_file(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GITHUB_TOKEN is not configured."
        return await self._github.read_pr_file(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
            path=inp["path"],
        )
