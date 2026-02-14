"""Per-task context variables for async isolation."""

from contextvars import ContextVar

current_thread_ts: ContextVar[str] = ContextVar("current_thread_ts")
