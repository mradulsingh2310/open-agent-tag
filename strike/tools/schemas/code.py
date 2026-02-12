"""Code-related tool schemas."""

from __future__ import annotations

from typing import Any

CODE_TOOLS: list[dict[str, Any]] = [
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
]
