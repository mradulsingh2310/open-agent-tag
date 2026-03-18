"""Per-task context variables for async isolation."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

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

# call_id of the parent Task tool that spawned the current subagent.
# Set alongside current_subagent so SSE consumers can link tool calls
# back to their parent agent card.
current_subagent_call_id: ContextVar[str | None] = ContextVar(
    "current_subagent_call_id", default=None
)

# Authenticated user's DB ID — set by API chat endpoint or Slack handler
# before running the agent.  Read by ToolDispatcher for user-scoped operations
# (e.g., memory store/search).
current_user_id: ContextVar[int | None] = ContextVar("current_user_id", default=None)

# Conversation ID for the current web session (set by API chat endpoint)
current_conversation_id: ContextVar[int | None] = ContextVar("current_conversation_id", default=None)

# Question emitter for web — pushes SSE events to the HTTP response
QuestionEmitterFn = Callable[[list[dict], str], Awaitable[None]]
current_question_emitter: ContextVar[QuestionEmitterFn | None] = ContextVar(
    "current_question_emitter", default=None
)
