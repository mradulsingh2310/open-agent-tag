"""Slack context tool schemas."""

from __future__ import annotations

from typing import Any

SLACK_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_slack",
        "description": (
            "Search Slack workspace messages. Supports Slack search modifiers: "
            "in:#channel, from:@user, before:YYYY-MM-DD, after:YYYY-MM-DD, "
            "is:thread, has:link, has:reaction, etc. Returns messages with "
            "permalinks, channels, and thread indicators."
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
            "Read a Slack thread by channel and timestamp. Returns verbatim "
            "messages for short threads (<=10), or a context-aware summary "
            "for longer threads. Pass user_query to focus the summary."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "channel": {
                    "type": "string",
                    "description": "Channel ID (e.g. C01234ABCDE)",
                },
                "thread_ts": {
                    "type": "string",
                    "description": "Thread parent timestamp (e.g. 1234567890.123456)",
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
            "context. Handles standard permalinks and reply-in-thread URLs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Slack permalink URL (https://workspace.slack.com/archives/...)",
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "list_slack_channels",
        "description": (
            "List pre-configured Slack channels with descriptions and keywords. "
            "Use this first to understand which channels to search."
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
            "search results or thread messages show [Image: ...] indicators."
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
