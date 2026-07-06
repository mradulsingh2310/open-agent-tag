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

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, HookMatcher
from claude_agent_sdk._errors import CLIConnectionError
from claude_agent_sdk._internal.message_parser import parse_message
from claude_agent_sdk.types import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock

from open_agent_tag.common.cost import CostTracker
from open_agent_tag.common.flags import MessageFlags
from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore

log = logging.getLogger("open_agent_tag.sdk_session")


class OpenAgentTagSDKClient(ClaudeSDKClient):
    """Extends ClaudeSDKClient to capture per-message usage from assistant messages.

    The SDK's parse_message() drops usage data from assistant messages, but we need
    the last non-sidechain assistant message's usage for accurate context window display.
    ResultMessage.usage is cumulative across all API calls in an agentic loop, which
    over-counts context when there are multiple tool-use steps.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.last_assistant_usage: dict[str, int] | None = None

    async def receive_messages(self):
        if not self._query:
            raise CLIConnectionError("Not connected. Call connect() first.")

        async for data in self._query.receive_messages():
            # Capture per-message usage from non-sidechain assistant messages
            if data.get("type") == "assistant" and not data.get("parent_tool_use_id"):
                msg_usage = data.get("message", {}).get("usage")
                if msg_usage:
                    self.last_assistant_usage = msg_usage
            yield parse_message(data)


@dataclass
class SDKSession:
    """State for a single SDK session tied to a Slack thread."""

    thread_ts: str
    client: OpenAgentTagSDKClient
    plan_mode: bool = False
    model_override: str | None = None
    last_activity: float = field(default_factory=time.time)
    worktree_path: str | None = None
    sdk_session_id: str | None = None
    context_tokens: int = 0  # Latest context window usage (snapshot, not cumulative)
    total_cost_usd: float = 0.0  # Session cumulative cost from CLI
    round_count: int = 0
    cost_tracker: CostTracker | None = None
    model_pricing: dict[str, dict[str, float]] = field(default_factory=dict)
    loaded_claude_mds: set[str] = field(default_factory=set)
    can_code: bool = True

    def touch(self) -> None:
        """Update last_activity timestamp."""
        self.last_activity = time.time()

    def record_usage(
        self,
        usage: dict,
        model: str = "unknown",
        session_cost_usd: float = 0.0,
    ) -> None:
        """Record latest context snapshot and session cost.

        Args:
            usage: Raw usage dict from CLI (includes input_tokens, cache_* tokens, output_tokens).
            model: Model name.
            session_cost_usd: Cumulative session cost from CLI (replaces, not added).
        """
        # Context = all input tokens including cached ones
        input_tokens = usage.get("input_tokens", 0)
        cache_creation = usage.get("cache_creation_input_tokens", 0)
        cache_read = usage.get("cache_read_input_tokens", 0)
        self.context_tokens = input_tokens + cache_creation + cache_read

        # Cost from CLI is already cumulative — compute delta for tracker
        cost_delta = session_cost_usd - self.total_cost_usd
        self.total_cost_usd = session_cost_usd
        self.round_count += 1

        if self.cost_tracker:
            self.cost_tracker.record(
                model=model,
                input_tokens=input_tokens + cache_creation + cache_read,
                output_tokens=usage.get("output_tokens", 0),
                model_pricing=self.model_pricing,
                total_cost_usd=cost_delta if cost_delta > 0 else None,
            )


class SDKSessionManager:
    """Maps session keys to Claude Agent SDK sessions.

    Session keys are either Slack thread_ts or str(conversation_id) for web.
    """

    def __init__(self, session_store: PostgresSessionStore | None = None) -> None:
        self._sessions: dict[str, SDKSession] = {}
        self._worktrees: dict[str, str] = {}  # session_key → worktree_path
        self._lock = asyncio.Lock()
        self._store = session_store

    @staticmethod
    def _is_session_alive(session: SDKSession) -> bool:
        """Check whether the SDK client's subprocess is still running."""
        client = session.client
        if client._query is None:
            return False
        transport = getattr(client._query, "_transport", None)
        if transport is None:
            return True
        if getattr(transport, "_ready", True) is False:
            return False
        process = getattr(transport, "_process", None)
        if process is None:
            return True
        returncode = getattr(process, "returncode", None)
        if returncode is not None and not isinstance(returncode, int):
            return True
        return returncode is None

    async def _resolve_resume_id(self, session_key: str, *, is_web: bool = False) -> str | None:
        """Look up the CLI session ID to resume, checking DB if available.

        Args:
            session_key: thread_ts (Slack) or str(conversation_id) (web).
            is_web: If True, lookup by conversation_id. If False, lookup by thread_ts.
        """
        if self._store:
            if is_web:
                # Branch session keys are "{conv_id}_b_{branch_id}" — extract conv_id
                conv_id_str = session_key.split("_b_")[0] if "_b_" in session_key else session_key
                record = await self._store.lookup_by_conversation_id(int(conv_id_str))
            else:
                record = await self._store.lookup_by_thread_ts(session_key)
            if record:
                log.info(
                    "Resuming session for %s from DB (sdk_session_id=%s)",
                    session_key,
                    record.sdk_session_id,
                )
                return record.sdk_session_id
        return None

    async def get_or_create(
        self,
        thread_ts: str,
        flags: MessageFlags,
        options_factory: callable,
        cost_tracker: CostTracker | None = None,
        model_pricing: dict[str, dict[str, float]] | None = None,
        can_code: bool = True,
        *,
        is_web: bool = False,
    ) -> SDKSession:
        """Get existing session or create a new one.

        Args:
            thread_ts: Session key (Slack thread_ts or str(conversation_id)).
            flags: Parsed message flags.
            options_factory: Callable that builds ClaudeAgentOptions for a new session.
            cost_tracker: Optional cost tracker for recording token usage.
            model_pricing: Optional pricing dict for cost calculations.
            is_web: If True, this is a web/API session (lookup by conversation_id).
        """
        async with self._lock:
            if thread_ts in self._sessions:
                session = self._sessions[thread_ts]
                if not self._is_session_alive(session):
                    log.warning("Cached session dead, evicting: %s", thread_ts)
                    dead = self._sessions.pop(thread_ts)
                    # Preserve sdk_session_id for resume on re-create
                    old_session = dead
                elif flags.model and flags.model != session.model_override:
                    # Atomically remove so no other coroutine can reference it
                    old_session = self._sessions.pop(thread_ts)
                else:
                    session.touch()
                    return session
            else:
                old_session = None

        # Create new session (or re-create with model switch)
        options = options_factory()

        if old_session:
            # Resume from the CLI's session ID
            if old_session.sdk_session_id:
                options.resume = old_session.sdk_session_id
            try:
                await old_session.client.__aexit__(None, None, None)
            except Exception:
                log.warning("Error closing old session during model switch", exc_info=True)
        else:
            # Cache miss — check DB for a previous session to resume
            resume_id = await self._resolve_resume_id(thread_ts, is_web=is_web)
            if resume_id:
                options.resume = resume_id

        client = OpenAgentTagSDKClient(options=options)
        await client.__aenter__()

        session = SDKSession(
            thread_ts=thread_ts,
            client=client,
            plan_mode=flags.plan_mode,
            model_override=flags.model,
            cost_tracker=cost_tracker,
            model_pricing=model_pricing or {},
            can_code=can_code,
        )

        if old_session:
            session.worktree_path = old_session.worktree_path
            session.sdk_session_id = old_session.sdk_session_id
            session.cost_tracker = old_session.cost_tracker or cost_tracker
            session.loaded_claude_mds = old_session.loaded_claude_mds
            session.context_tokens = old_session.context_tokens
            session.total_cost_usd = old_session.total_cost_usd
            session.round_count = old_session.round_count
            session.model_pricing = old_session.model_pricing

        async with self._lock:
            if thread_ts in self._sessions:
                # Another coroutine already installed a session — defer to it
                await client.__aexit__(None, None, None)
                existing = self._sessions[thread_ts]
                existing.touch()
                return existing

            self._sessions[thread_ts] = session
            log.info(
                "Created %s SDK session for thread %s",
                "model-switched" if old_session else "new",
                thread_ts,
            )
            return session

    def record_worktree(self, thread_ts: str, worktree_path: str) -> None:
        """Store thread_ts → worktree_path mapping."""
        self._worktrees[thread_ts] = worktree_path

    def get_worktree_for_thread(self, thread_ts: str) -> str | None:
        """Find the worktree path for this thread."""
        return self._worktrees.get(thread_ts)

    async def create_fresh_session(
        self,
        thread_ts: str,
        flags: MessageFlags,
        options_factory: callable,
        is_proceed: bool = False,
        cost_tracker: CostTracker | None = None,
        model_pricing: dict[str, dict[str, float]] | None = None,
        can_code: bool = True,
    ) -> SDKSession:
        """Always create a new session, destroying any existing one for this thread."""
        # Destroy existing session first
        await self.cancel(thread_ts)

        options = options_factory()
        client = OpenAgentTagSDKClient(options=options)
        await client.__aenter__()

        session = SDKSession(
            thread_ts=thread_ts,
            client=client,
            plan_mode=flags.plan_mode,
            model_override=flags.model,
            cost_tracker=cost_tracker,
            model_pricing=model_pricing or {},
            can_code=can_code,
        )

        async with self._lock:
            self._sessions[thread_ts] = session

        log.info("Created fresh SDK session for thread %s", thread_ts)
        return session

    async def send_message(self, thread_ts: str, message: str) -> AsyncIterator[AssistantMessage]:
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

    async def evict_dead(self, thread_ts: str) -> None:
        """Remove a session whose subprocess has died (no graceful close)."""
        async with self._lock:
            session = self._sessions.pop(thread_ts, None)
        if session:
            log.warning("Evicted dead session for thread %s", thread_ts)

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
