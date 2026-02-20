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
from uuid import uuid4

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
    worktree_path: str | None = None
    prev_session_id: str | None = None
    session_id: str = field(default_factory=lambda: str(uuid4()))
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    round_count: int = 0
    cost_tracker: CostTracker | None = None
    model_pricing: dict[str, dict[str, float]] = field(default_factory=dict)
    loaded_claude_mds: set[str] = field(default_factory=set)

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
        self._session_history: dict[str, list[str]] = {}  # thread_ts → [session_ids]
        self._session_worktrees: dict[str, str] = {}  # session_id → worktree_path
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
                # If model changed, recreate session with resume
                if flags.model and flags.model != session.model_override:
                    old_session = session
                    # Fall through to create new session
                else:
                    session.touch()
                    return session
            else:
                old_session = None

        # Create new session (or re-create with model switch)
        options = options_factory()
        if old_session:
            options.resume = old_session.session_id
            try:
                await old_session.client.__aexit__(None, None, None)
            except Exception:
                log.warning("Error closing old session during model switch", exc_info=True)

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

        # Carry over state from old session if model switch
        if old_session:
            session.worktree_path = old_session.worktree_path
            session.cost_tracker = old_session.cost_tracker or cost_tracker
            session.loaded_claude_mds = old_session.loaded_claude_mds
            session.total_input_tokens = old_session.total_input_tokens
            session.total_output_tokens = old_session.total_output_tokens
            session.round_count = old_session.round_count
            session.model_pricing = old_session.model_pricing
            if old_session.worktree_path:
                self._session_worktrees[session.session_id] = old_session.worktree_path

        async with self._lock:
            if thread_ts in self._sessions and old_session is None:
                # Race condition: another coroutine created session first
                await client.__aexit__(None, None, None)
                existing = self._sessions[thread_ts]
                existing.touch()
                return existing

            self._sessions[thread_ts] = session
            self._track_session(thread_ts, session)
            log.info(
                "Created %s SDK session %s for thread %s",
                "model-switched" if old_session else "new",
                session.session_id,
                thread_ts,
            )
            return session

    def _track_session(self, thread_ts: str, session: SDKSession) -> None:
        """Record a session in the thread history (call under lock)."""
        if thread_ts not in self._session_history:
            self._session_history[thread_ts] = []
        self._session_history[thread_ts].append(session.session_id)

    def record_worktree(self, session_id: str, worktree_path: str) -> None:
        """Store a session_id → worktree_path mapping."""
        self._session_worktrees[session_id] = worktree_path

    def get_worktree_for_thread(self, thread_ts: str) -> str | None:
        """Find the most recent worktree path for any session in this thread."""
        session_ids = self._session_history.get(thread_ts, [])
        for sid in reversed(session_ids):
            wt = self._session_worktrees.get(sid)
            if wt:
                return wt
        return None

    async def create_fresh_session(
        self,
        thread_ts: str,
        flags: MessageFlags,
        options_factory: callable,
        prev_session_id: str | None = None,
        cost_tracker: CostTracker | None = None,
        model_pricing: dict[str, dict[str, float]] | None = None,
    ) -> SDKSession:
        """Always create a new session, destroying any existing one for this thread."""
        # Destroy existing session first
        await self.cancel(thread_ts)

        options = options_factory()
        client = ClaudeSDKClient(options=options)
        await client.__aenter__()

        session = SDKSession(
            thread_ts=thread_ts,
            client=client,
            plan_mode=flags.plan_mode,
            model_override=flags.model,
            prev_session_id=prev_session_id,
            cost_tracker=cost_tracker,
            model_pricing=model_pricing or {},
        )

        async with self._lock:
            self._sessions[thread_ts] = session
            self._track_session(thread_ts, session)

        log.info(
            "Created fresh SDK session %s for thread %s", session.session_id, thread_ts
        )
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

    async def cleanup_idle(
        self,
        ttl_seconds: int = 3600,
        skip_threads: set[str] | None = None,
    ) -> int:
        """Remove sessions idle longer than ttl_seconds. Returns count removed."""
        cutoff = time.time() - ttl_seconds
        skip = skip_threads or set()
        to_remove: list[str] = []

        async with self._lock:
            for ts, session in self._sessions.items():
                if ts in skip:
                    continue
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
