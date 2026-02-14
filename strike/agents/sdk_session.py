"""Claude Agent SDK session manager.

Maps Slack thread_ts to persistent SDK client sessions, handling
lifecycle, message routing, and cleanup.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from claude_agent_sdk import ClaudeSDKClient, ClaudeAgentOptions, HookMatcher
from claude_agent_sdk.types import AssistantMessage, TextBlock, ToolUseBlock

from strike.common.cost import CostTracker
from strike.common.flags import MessageFlags

log = logging.getLogger("strike.sdk_session")


@dataclass
class SDKSession:
    """State for a single SDK session tied to a Slack thread."""

    thread_ts: str
    client: ClaudeSDKClient
    plan_mode: bool = False
    model_override: str | None = None
    last_activity: float = field(default_factory=time.time)
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    round_count: int = 0
    cost_tracker: CostTracker | None = None
    model_pricing: dict[str, dict[str, float]] = field(default_factory=dict)

    def touch(self) -> None:
        """Update last_activity timestamp."""
        self.last_activity = time.time()

    def record_usage(
        self, input_tokens: int, output_tokens: int, model: str = "unknown"
    ) -> None:
        """Accumulate token usage and record cost if tracker available."""
        self.total_input_tokens += input_tokens
        self.total_output_tokens += output_tokens
        self.round_count += 1

        if self.cost_tracker:
            self.cost_tracker.record(
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                model_pricing=self.model_pricing,
            )


class SDKSessionManager:
    """Maps Slack thread_ts to Claude Agent SDK sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, SDKSession] = {}
        self._lock = asyncio.Lock()

    async def get_or_create(
        self,
        thread_ts: str,
        flags: MessageFlags,
        options_factory: callable,
        cost_tracker: CostTracker | None = None,
        model_pricing: dict[str, dict[str, float]] | None = None,
    ) -> SDKSession:
        """Get existing session or create a new one.

        Args:
            thread_ts: Slack thread timestamp (session key).
            flags: Parsed message flags.
            options_factory: Callable that builds ClaudeAgentOptions for a new session.
            cost_tracker: Optional cost tracker for recording token usage.
            model_pricing: Optional pricing dict for cost calculations.
        """
        async with self._lock:
            if thread_ts in self._sessions:
                session = self._sessions[thread_ts]
                session.touch()
                return session

        options = options_factory()
        client = ClaudeSDKClient(options=options)
        await client.__aenter__()

        session = SDKSession(
            thread_ts=thread_ts,
            client=client,
            plan_mode=flags.plan_mode,
            model_override=flags.model,
            cost_tracker=cost_tracker,
            model_pricing=model_pricing or {},
        )

        async with self._lock:
            if thread_ts in self._sessions:
                await client.__aexit__(None, None, None)
                existing = self._sessions[thread_ts]
                existing.touch()
                return existing

            self._sessions[thread_ts] = session
            log.info("Created new SDK session for thread %s", thread_ts)
            return session

    async def send_message(
        self, thread_ts: str, message: str
    ) -> AsyncIterator[AssistantMessage]:
        """Send a message to an existing session and yield response messages.

        Raises KeyError if no session exists for this thread.
        """
        async with self._lock:
            session = self._sessions.get(thread_ts)
            if session is None:
                raise KeyError(f"No active session for thread {thread_ts}")
            session.touch()

        await session.client.query(message)
        async for msg in session.client.receive_response():
            yield msg

    async def cancel(self, thread_ts: str) -> None:
        """Cancel and remove a session."""
        async with self._lock:
            session = self._sessions.pop(thread_ts, None)

        if session is None:
            return

        log.info("Cancelling session for thread %s", thread_ts)
        try:
            await session.client.__aexit__(None, None, None)
        except Exception:
            log.warning("Error closing SDK client for %s", thread_ts, exc_info=True)

    async def cleanup_idle(self, ttl_seconds: int = 3600) -> int:
        """Remove sessions idle longer than ttl_seconds. Returns count removed."""
        cutoff = time.time() - ttl_seconds
        to_remove: list[str] = []

        async with self._lock:
            for ts, session in self._sessions.items():
                if session.last_activity < cutoff:
                    to_remove.append(ts)

        removed = 0
        for ts in to_remove:
            await self.cancel(ts)
            removed += 1

        if removed:
            log.info("Cleaned up %d idle sessions", removed)
        return removed

    async def close_all(self) -> None:
        """Gracefully close all sessions (for shutdown)."""
        async with self._lock:
            threads = list(self._sessions.keys())

        for ts in threads:
            await self.cancel(ts)

    def active_count(self) -> int:
        """Return number of active sessions."""
        return len(self._sessions)

    def get_session(self, thread_ts: str) -> SDKSession | None:
        """Get a session without creating one. Returns None if not found."""
        return self._sessions.get(thread_ts)
