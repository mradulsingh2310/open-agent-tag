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
    recipient_team_id: str | None = None
    recipient_user_id: str | None = None


current_slack_context: ContextVar[SlackContext | None] = ContextVar(
    "current_slack_context", default=None
)

# Which subagent is currently active (set by the runner, read by hooks).
# Transport-agnostic — not tied to Slack or any specific consumer.
current_subagent: ContextVar[str | None] = ContextVar("current_subagent", default=None)
