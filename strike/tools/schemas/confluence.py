"""Confluence tool schemas."""

from __future__ import annotations

from typing import Any

CONFLUENCE_TOOLS: list[dict[str, Any]] = [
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
]
