"""Tests for the ContextVar-based tool event emitter."""

from __future__ import annotations

import asyncio

import pytest

from open_agent_tag.common.sse_emitter import (
    ToolEventEmitter,
    _noop_emitter,
    current_tool_emitter,
)

pytestmark = pytest.mark.asyncio


class TestNoopEmitter:
    """The default emitter should silently accept any event."""

    async def test_noop_emitter_accepts_none(self):
        await _noop_emitter(None)

    async def test_noop_emitter_accepts_dict(self):
        await _noop_emitter({"type": "tool_start", "call_id": "abc"})

    async def test_noop_emitter_accepts_string(self):
        await _noop_emitter("some event")


class TestCurrentToolEmitter:
    """ContextVar behaviour for current_tool_emitter."""

    async def test_default_is_noop(self):
        emitter = current_tool_emitter.get()
        assert emitter is _noop_emitter

    async def test_set_and_get_custom_emitter(self):
        captured: list = []

        async def _custom(event):
            captured.append(event)

        token = current_tool_emitter.set(_custom)
        try:
            emitter = current_tool_emitter.get()
            await emitter("hello")
            assert captured == ["hello"]
        finally:
            current_tool_emitter.reset(token)

    async def test_reset_restores_noop(self):
        async def _custom(event):
            pass

        token = current_tool_emitter.set(_custom)
        current_tool_emitter.reset(token)
        assert current_tool_emitter.get() is _noop_emitter

    async def test_emitter_isolation_across_tasks(self):
        """Each asyncio.Task inherits the ContextVar value at creation time,
        but mutations inside a task don't leak to the parent."""
        results: dict[str, str] = {}

        async def _task_a():
            async def _emitter_a(event):
                pass

            current_tool_emitter.set(_emitter_a)
            results["a"] = current_tool_emitter.get().__name__

        async def _task_b():
            results["b"] = current_tool_emitter.get().__name__

        # Both tasks start with the default noop emitter
        await asyncio.gather(
            asyncio.create_task(_task_a()),
            asyncio.create_task(_task_b()),
        )
        # Task A changed its own copy; task B still sees noop
        assert results["a"] == "_emitter_a"
        assert results["b"] == "_noop_emitter"
        # Parent context is also unchanged
        assert current_tool_emitter.get() is _noop_emitter
