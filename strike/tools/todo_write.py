"""The todo_write MCP tool — native tool for agent task tracking.

Non-blocking tool that accepts a full-replace todo list and returns
a formatted confirmation. Persisted as regular tool messages (no new DB table).
"""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import tool

_TODO_SCHEMA = {
    "type": "object",
    "properties": {
        "todos": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {
                        "type": "string",
                        "description": "Unique identifier for this todo item.",
                    },
                    "content": {
                        "type": "string",
                        "description": "Short description of the task (1 line).",
                    },
                    "status": {
                        "type": "string",
                        "enum": ["pending", "in_progress", "completed"],
                        "description": "Current status of the task.",
                    },
                },
                "required": ["id", "content", "status"],
            },
            "description": "The complete list of todo items (full-replace on each call).",
        },
    },
    "required": ["todos"],
}

_STATUS_ICONS = {
    "completed": "[x]",
    "in_progress": "[~]",
    "pending": "[ ]",
}


def build_todo_write_tool():
    """Create and return the todo_write tool function."""

    @tool(
        "todo_write",
        (
            "Create or update a todo/task checklist for tracking progress on multi-step work. "
            "Each call sends the FULL list (full-replace). Use for coding tasks (always) "
            "and complex non-coding tasks (3+ steps). Mark items completed as you finish them."
        ),
        _TODO_SCHEMA,
    )
    async def todo_write(args: dict[str, Any]) -> dict[str, Any]:
        todos = args.get("todos", [])
        if not todos:
            return {"content": [{"type": "text", "text": "Error: No todos provided."}]}

        completed = sum(1 for t in todos if t.get("status") == "completed")
        total = len(todos)

        lines = []
        for t in todos:
            icon = _STATUS_ICONS.get(t.get("status", "pending"), "[ ]")
            lines.append(f"  {icon} {t.get('content', '(no content)')}")

        summary = f"Todos updated ({completed}/{total} completed):\n" + "\n".join(lines)
        return {"content": [{"type": "text", "text": summary}]}

    return todo_write
