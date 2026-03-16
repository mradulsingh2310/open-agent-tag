"""ContextVar-based tool event emitter for real-time SSE streaming.

Hooks (PreToolUse/PostToolUse) call the emitter to push SSE events
directly to the HTTP response, bypassing the SDK message boundary delay.

The default is a no-op so non-web transports (Slack, tests) are unaffected.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Callable, Awaitable, Any

ToolEventEmitter = Callable[[Any], Awaitable[None]]


async def _noop_emitter(event: Any) -> None:
    pass


current_tool_emitter: ContextVar[ToolEventEmitter] = ContextVar(
    "current_tool_emitter", default=_noop_emitter
)
