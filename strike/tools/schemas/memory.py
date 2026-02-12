"""Memory tool schemas."""

from __future__ import annotations

from typing import Any

MEMORY_TOOLS: list[dict[str, Any]] = [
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
]
