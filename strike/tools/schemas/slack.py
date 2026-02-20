"""Slack context tool schemas."""

from __future__ import annotations

from typing import Any

SLACK_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_slack",
        "description": (
            "Search Slack workspace messages by keyword. Supports Slack search "
            "modifiers: in:#channel, from:@user, before:YYYY-MM-DD, "
            "after:YYYY-MM-DD, is:thread, has:link, has:reaction. Returns "
            "messages with permalinks, channels, and thread indicators.\n"
            'Example: {"query": "deploy incident in:#engineering after:2024-01-01"}'
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Search query. Use Slack modifiers for precision: "
                        "'deploy incident in:#engineering after:2024-01-01'"
                    ),
                },
                "count": {
                    "type": "integer",
                    "description": "Max results to return (default 20)",
                },
                "sort": {
                    "type": "string",
                    "description": "Sort order: 'timestamp' (default) or 'score'",
                    "enum": ["timestamp", "score"],
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_slack_thread",
        "description": (
            "Read a full Slack thread given a channel ID and thread timestamp. "
            "Only use when you already have a channel ID and thread_ts from a "
            "previous tool result (e.g. resolve_slack_link or search_slack). "
            "Do NOT extract these from URLs manually — use resolve_slack_link "
            "for URLs instead.\n"
            'Example: {"channel": "C09S0S60MRB", "thread_ts": "1771590424.389089"}'
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "channel": {
                    "type": "string",
                    "description": "Channel ID (e.g. C09S0S60MRB)",
                },
                "thread_ts": {
                    "type": "string",
                    "description": "Thread parent timestamp (e.g. 1771590424.389089)",
                },
                "user_query": {
                    "type": "string",
                    "description": (
                        "The user's original question — helps focus thread "
                        "summarization on relevant information"
                    ),
                },
            },
            "required": ["channel", "thread_ts"],
        },
    },
    {
        "name": "resolve_slack_link",
        "description": (
            "Resolve a Slack permalink URL to its message content and thread "
            "context. ALWAYS use this tool when the user's message contains a "
            "Slack URL (https://*.slack.com/archives/...). Do NOT try to parse "
            "the URL yourself or call read_slack_thread directly.\n"
            'Example: {"url": "https://myworkspace.slack.com/archives/C09S0S60MRB/p1771590424389089"}'
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": (
                        "Slack permalink URL, e.g. "
                        "https://myworkspace.slack.com/archives/C09S0S60MRB/p1771590424389089"
                    ),
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "list_slack_channels",
        "description": (
            "List pre-configured Slack channels with descriptions and keywords. "
            "Use this first to understand which channels to search. "
            "Takes no parameters."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "fetch_slack_image",
        "description": (
            "Fetch a Slack image by file ID for visual analysis. Use when "
            "search results or thread messages show [Image: ...] indicators.\n"
            'Example: {"file_id": "F07B1C2D3E4"}'
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "file_id": {
                    "type": "string",
                    "description": "Slack file ID from [Image: ... (file_id: F...)] indicators",
                },
            },
            "required": ["file_id"],
        },
    },
]
