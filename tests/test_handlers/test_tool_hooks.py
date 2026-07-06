"""Tests for _inject_tool_start_hook and _inject_tool_end_hook.

Verifies that:
  - Hooks create correct ToolStart/ToolEnd events
  - Hooks call the ContextVar emitter for real-time SSE
  - Hooks enqueue events for the generator (DB persistence)
  - Hooks handle missing tool_use_id gracefully
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from open_agent_tag.agents.events import ToolEnd, ToolStart
from open_agent_tag.agents.runner import _inject_tool_end_hook, _inject_tool_start_hook
from open_agent_tag.common.sse_emitter import current_tool_emitter

pytestmark = pytest.mark.asyncio


# ── Helpers ───────────────────────────────────────────────────────────────


def _make_hooks_dict() -> dict:
    """Empty hooks dict (same structure build_hooks() returns)."""
    return {}


def _make_hook_input(
    tool_name: str = "Read",
    tool_input: dict | None = None,
    tool_response: str | None = None,
    is_error: bool = False,
) -> dict:
    """Build a minimal HookInput-like dict."""
    d: dict = {
        "tool_name": tool_name,
        "tool_input": tool_input or {"path": "/foo/bar.py"},
    }
    if tool_response is not None:
        d["tool_response"] = tool_response
    if is_error:
        d["is_error"] = True
    return d


class _FakeHookContext:
    """Minimal stand-in for HookContext."""
    pass


# ── _inject_tool_start_hook ──────────────────────────────────────────────


class TestInjectToolStartHook:
    async def test_creates_tool_start_event_and_enqueues(self):
        hooks = _make_hooks_dict()
        queue: asyncio.Queue = asyncio.Queue()
        _inject_tool_start_hook(hooks, queue)

        assert "PreToolUse" in hooks
        hook_fn = hooks["PreToolUse"][0].hooks[0]

        result = await hook_fn(
            _make_hook_input("Grep", {"pattern": "foo"}),
            "call_001",
            _FakeHookContext(),
        )
        assert result == {}

        event = queue.get_nowait()
        assert isinstance(event, ToolStart)
        assert event.call_id == "call_001"
        assert event.tool_name == "Grep"
        assert event.tool_input == {"pattern": "foo"}

    async def test_calls_contextvar_emitter(self):
        """The hook should call current_tool_emitter.get() with the event."""
        emitted: list = []

        async def _capture(event):
            emitted.append(event)

        token = current_tool_emitter.set(_capture)
        try:
            hooks = _make_hooks_dict()
            queue: asyncio.Queue = asyncio.Queue()
            _inject_tool_start_hook(hooks, queue)

            hook_fn = hooks["PreToolUse"][0].hooks[0]
            await hook_fn(
                _make_hook_input("Edit", {"file_path": "/x.py"}),
                "call_002",
                _FakeHookContext(),
            )

            assert len(emitted) == 1
            assert isinstance(emitted[0], ToolStart)
            assert emitted[0].call_id == "call_002"
        finally:
            current_tool_emitter.reset(token)

    async def test_noop_when_no_tool_use_id(self):
        hooks = _make_hooks_dict()
        queue: asyncio.Queue = asyncio.Queue()
        _inject_tool_start_hook(hooks, queue)

        hook_fn = hooks["PreToolUse"][0].hooks[0]
        result = await hook_fn(
            _make_hook_input(),
            None,  # no tool_use_id
            _FakeHookContext(),
        )
        assert result == {}
        assert queue.empty()

    async def test_appends_to_existing_pre_tool_use_hooks(self):
        """If PreToolUse already has hooks, the new one is appended."""
        from claude_agent_sdk import HookMatcher

        existing_hook = AsyncMock(return_value={})
        hooks = {"PreToolUse": [HookMatcher(hooks=[existing_hook])]}
        queue: asyncio.Queue = asyncio.Queue()

        _inject_tool_start_hook(hooks, queue)

        # Should have 2 hooks now
        assert len(hooks["PreToolUse"][0].hooks) == 2
        assert hooks["PreToolUse"][0].hooks[0] is existing_hook

    async def test_reads_current_subagent(self):
        """Hook should include subagent_name from current_subagent ContextVar."""
        from open_agent_tag.common.context import current_subagent

        sub_token = current_subagent.set("code-explorer")
        try:
            hooks = _make_hooks_dict()
            queue: asyncio.Queue = asyncio.Queue()
            _inject_tool_start_hook(hooks, queue)

            hook_fn = hooks["PreToolUse"][0].hooks[0]
            await hook_fn(
                _make_hook_input("Bash", {"command": "ls"}),
                "call_sub",
                _FakeHookContext(),
            )

            event = queue.get_nowait()
            assert event.subagent_name == "code-explorer"
        finally:
            current_subagent.reset(sub_token)


# ── _inject_tool_end_hook ────────────────────────────────────────────────


class TestInjectToolEndHook:
    async def test_creates_tool_end_event_and_enqueues(self):
        hooks = _make_hooks_dict()
        queue: asyncio.Queue = asyncio.Queue()
        _inject_tool_end_hook(hooks, queue)

        hook_fn = hooks["PostToolUse"][0].hooks[0]
        result = await hook_fn(
            _make_hook_input("Read", {"path": "/x"}, tool_response="contents"),
            "call_010",
            _FakeHookContext(),
        )
        assert result == {}

        event = queue.get_nowait()
        assert isinstance(event, ToolEnd)
        assert event.call_id == "call_010"
        assert event.tool_name == "Read"
        assert event.output == "contents"
        assert event.is_error is False

    async def test_calls_contextvar_emitter(self):
        emitted: list = []

        async def _capture(event):
            emitted.append(event)

        token = current_tool_emitter.set(_capture)
        try:
            hooks = _make_hooks_dict()
            queue: asyncio.Queue = asyncio.Queue()
            _inject_tool_end_hook(hooks, queue)

            hook_fn = hooks["PostToolUse"][0].hooks[0]
            await hook_fn(
                _make_hook_input("Write", {"file_path": "/y"}, tool_response="ok"),
                "call_011",
                _FakeHookContext(),
            )

            assert len(emitted) == 1
            assert isinstance(emitted[0], ToolEnd)
            assert emitted[0].call_id == "call_011"
        finally:
            current_tool_emitter.reset(token)

    async def test_detects_error_from_response_prefix(self):
        """Responses starting with 'Error:' should set is_error=True."""
        hooks = _make_hooks_dict()
        queue: asyncio.Queue = asyncio.Queue()
        _inject_tool_end_hook(hooks, queue)

        hook_fn = hooks["PostToolUse"][0].hooks[0]
        await hook_fn(
            _make_hook_input("Bash", {"command": "rm"}, tool_response="Error: permission denied"),
            "call_err",
            _FakeHookContext(),
        )

        event = queue.get_nowait()
        assert event.is_error is True

    async def test_noop_when_no_tool_use_id(self):
        hooks = _make_hooks_dict()
        queue: asyncio.Queue = asyncio.Queue()
        _inject_tool_end_hook(hooks, queue)

        hook_fn = hooks["PostToolUse"][0].hooks[0]
        result = await hook_fn(_make_hook_input(), None, _FakeHookContext())
        assert result == {}
        assert queue.empty()


# ── Both hooks together ──────────────────────────────────────────────────


class TestBothHooksTogether:
    async def test_start_and_end_both_emit_and_enqueue(self):
        """Simulate a full tool lifecycle: start → end."""
        emitted: list = []

        async def _capture(event):
            emitted.append(event)

        token = current_tool_emitter.set(_capture)
        try:
            hooks = _make_hooks_dict()
            queue: asyncio.Queue = asyncio.Queue()
            _inject_tool_start_hook(hooks, queue)
            _inject_tool_end_hook(hooks, queue)

            # PreToolUse fires
            start_hook = hooks["PreToolUse"][0].hooks[0]
            await start_hook(
                _make_hook_input("Read", {"path": "/f"}),
                "call_full",
                _FakeHookContext(),
            )

            # PostToolUse fires
            end_hook = hooks["PostToolUse"][0].hooks[0]
            await end_hook(
                _make_hook_input("Read", {"path": "/f"}, tool_response="data"),
                "call_full",
                _FakeHookContext(),
            )

            # Emitter got both events
            assert len(emitted) == 2
            assert isinstance(emitted[0], ToolStart)
            assert isinstance(emitted[1], ToolEnd)

            # Queue got both events
            events = []
            while not queue.empty():
                events.append(queue.get_nowait())
            assert len(events) == 2
            assert isinstance(events[0], ToolStart)
            assert isinstance(events[1], ToolEnd)
            assert events[0].call_id == events[1].call_id == "call_full"
        finally:
            current_tool_emitter.reset(token)
