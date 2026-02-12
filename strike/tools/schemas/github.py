"""GitHub Pull Request tool schemas."""

from __future__ import annotations

from typing import Any

GITHUB_TOOLS: list[dict[str, Any]] = [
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
