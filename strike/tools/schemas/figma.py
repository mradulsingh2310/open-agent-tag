"""Figma tool schemas."""

from __future__ import annotations

from typing import Any

FIGMA_TOOLS: list[dict[str, Any]] = [
    {
        "name": "browse_figma_files",
        "description": "List all Figma files as a compact list (name, key, project, date). Review the list yourself and pick relevant files to read with read_figma_file.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "Optional: limit to a specific Figma project ID",
                },
            },
        },
    },
    {
        "name": "read_figma_file",
        "description": "Read a Figma file's structure. Default depth=2 gives pages and top-level frames. To drill into a specific section, call again with that node_id and a higher depth.",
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
                "depth": {
                    "type": "integer",
                    "description": "How deep into the document tree (default 2). Use higher values when drilling into a specific node_id.",
                },
                "include_comments": {
                    "type": "boolean",
                    "description": "Whether to include file comments (default true)",
                },
            },
            "required": ["file_key"],
        },
    },
]
