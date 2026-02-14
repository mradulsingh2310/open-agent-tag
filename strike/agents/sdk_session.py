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

    def touch(self) -> None:
        """Update last_activity timestamp."""
        self.last_activity = time.time()

    def record_usage(self, input_tokens: int, output_tokens: int) -> None:
        """Accumulate token usage for session stats."""
        self.total_input_tokens += input_tokens
        self.total_output_tokens += output_tokens
        self.round_count += 1


class SDKSessionManager:
    """Maps Slack thread_ts to Claude Agent SDK sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, SDKSession] = {}
        self._lock = asyncio.Lock()

    async def get_or_create(
        self,
        thread_ts: str,
        flags: MessageFlags,
        options_factory: callable,  # () -> ClaudeAgentOptions
    ) -> SDKSession:
        """Get existing session or create a new one.

        Args:
            thread_ts: Slack thread timestamp (session key).
            flags: Parsed message flags.
            options_factory: Callable that builds ClaudeAgentOptions for a new session.
        """
        async with self._lock:
            if thread_ts in self._sessions:
                session = self._sessions[thread_ts]
                session.touch()
                return session

        # Create outside the lock to avoid holding it during SDK init
        options = options_factory()
        client = ClaudeSDKClient(options=options)
        await client.__aenter__()

        session = SDKSession(
            thread_ts=thread_ts,
            client=client,
            plan_mode=flags.plan_mode,
            model_override=flags.model,
        )

        async with self._lock:
            # Double-check: another coroutine may have created it
            if thread_ts in self._sessions:
                # Clean up the one we just created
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
