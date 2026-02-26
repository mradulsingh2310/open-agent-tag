"""Per-task context variables for async isolation."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

current_thread_ts: ContextVar[str] = ContextVar("current_thread_ts")


@dataclass
class SlackContext:
    """Slack client + channel available to MCP tool handlers."""

    client: Any
    channel: str


current_slack_context: ContextVar[SlackContext | None] = ContextVar(
    "current_slack_context", default=None
)
