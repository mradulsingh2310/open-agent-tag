"""Integration tests for cost tracking in agent_runner.

This test suite verifies that usage from ResultMessage is correctly recorded
in the CostTracker, since AssistantMessage does not expose usage information.

The bug: Stop hook fires BEFORE ResultMessage is processed, leading to
"COST SUMMARY: ... — no API calls recorded" in logs.

The fix: Record usage from ResultMessage in the message processing loop.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from strike.common.cost import CostTracker
from strike.agents.sdk_session import SDKSession
from strike.agents.sdk_hooks import build_stop_hook


# Simulated SDK message types (mirroring claude_agent_sdk.types)
@dataclass
class MockAssistantMessage:
    """Mock AssistantMessage - does NOT have usage attribute."""

    content: list[Any]
    model: str = "claude-sonnet-4-5-20250929"
    parent_tool_use_id: str | None = None
    error: str | None = None


@dataclass
class MockTextBlock:
    """Mock TextBlock."""

    text: str


@dataclass
class MockResultMessage:
    """Mock ResultMessage - HAS usage and total_cost_usd attributes."""

    usage: dict[str, Any] | None
    total_cost_usd: float | None = None
    subtype: str = "success"
    duration_ms: int = 5000
    duration_api_ms: int = 3000
    is_error: bool = False
    num_turns: int = 1
    session_id: str = "test-session-id"
    result: str | None = "Done"


MODEL_PRICING = {
    "claude-sonnet-4-5-20250929": {"input": 3.0, "output": 15.0},
    "claude-haiku-4-5-20251001": {"input": 1.0, "output": 5.0},
}


class TestCostTrackingBug:
    """Tests that demonstrate the cost tracking bug."""

    def test_assistant_message_has_no_usage_attribute(self):
        """Verify that AssistantMessage does not have usage attribute."""
        msg = MockAssistantMessage(content=[MockTextBlock(text="Hello")])

        # getattr returns None for non-existent attribute with default
        usage = getattr(msg, "usage", None)
        assert usage is None, "AssistantMessage should NOT have a 'usage' attribute"

    def test_result_message_has_usage_attribute(self):
        """Verify that ResultMessage HAS usage attribute."""
        msg = MockResultMessage(
            usage={"input_tokens": 100, "output_tokens": 50},
            total_cost_usd=0.00105,
        )

        assert msg.usage is not None
        assert msg.usage["input_tokens"] == 100
        assert msg.usage["output_tokens"] == 50
        assert msg.total_cost_usd == 0.00105

    @pytest.mark.asyncio
    async def test_stop_hook_runs_before_result_message(self):
        """
        BUG DEMONSTRATION: Stop hook fires before ResultMessage is processed.

        Message order in the SDK:
        1. AssistantMessage(s) - no usage info
        2. Stop hook fires - logs "no API calls recorded"
        3. ResultMessage - contains actual usage

        This test shows the bug: the Stop hook's log_summary() sees empty tracker.
        """
        tracker = CostTracker("test_session")
        tracker.set_phase("agent")

        # Create a mock session with the tracker
        session = MagicMock(spec=SDKSession)
        session.cost_tracker = tracker
        session.round_count = 0
        session.total_input_tokens = 0
        session.total_output_tokens = 0

        session_holder = [session]
        start_time = time.monotonic()

        # Build the stop hook
        stop_hook = build_stop_hook(session_holder, start_time)

        # Simulate: Stop hook fires BEFORE ResultMessage is processed
        # At this point, the tracker has NO entries because:
        # 1. AssistantMessage doesn't have usage
        # 2. ResultMessage hasn't been processed yet

        hook_input = {}  # Stop hook doesn't need specific input
        result = await stop_hook(hook_input, None, MagicMock())

        # The result is empty dict (hook doesn't modify anything)
        assert result == {}

        # BUG: At this point, tracker.entries is EMPTY
        # The log_summary() would log "no API calls recorded"
        assert len(tracker.entries) == 0, (
            "BUG CONFIRMED: Stop hook fires with empty tracker, "
            "ResultMessage hasn't been processed yet"
        )

    @pytest.mark.asyncio
    async def test_usage_recorded_from_result_message_fix(self):
        """
        FIX VALIDATION: Record usage from ResultMessage.

        After processing ResultMessage, the tracker should have entries.
        """
        tracker = CostTracker("test_session")
        tracker.set_phase("agent")

        # Simulate: Process ResultMessage (what the fix should do)
        result_msg = MockResultMessage(
            usage={"input_tokens": 100, "output_tokens": 50},
            total_cost_usd=0.00105,
        )

        # THE FIX: Record usage from ResultMessage
        if result_msg.usage:
            tracker.record(
                model="claude-sonnet-4-5-20250929",
                input_tokens=result_msg.usage.get("input_tokens", 0),
                output_tokens=result_msg.usage.get("output_tokens", 0),
                model_pricing=MODEL_PRICING,
            )

        # Now the tracker has the entry
        assert len(tracker.entries) == 1
        assert tracker.total_input_tokens() == 100
        assert tracker.total_output_tokens() == 50

        # Cost calculation: (100 * 3 + 50 * 15) / 1,000,000 = 0.00105
        assert tracker.total_cost() == pytest.approx(0.00105)


class TestSimulatedMessageFlow:
    """Simulate the full message flow as it happens in agent_runner."""

    @pytest.mark.asyncio
    async def test_original_buggy_flow(self):
        """
        Simulate the original buggy flow in agent_runner.

        This is what currently happens:
        1. Receive AssistantMessage → try to get usage → None
        2. Stop hook fires → log_summary() → "no API calls recorded"
        3. Receive ResultMessage → log usage but tracker already logged
        """
        tracker = CostTracker("sdk_session_test")
        tracker.set_phase("agent")

        session = MagicMock(spec=SDKSession)
        session.cost_tracker = tracker
        session.total_input_tokens = 0
        session.total_output_tokens = 0
        session.round_count = 0
        session.model_pricing = MODEL_PRICING

        def record_usage(input_tokens: int, output_tokens: int, model: str):
            session.total_input_tokens += input_tokens
            session.total_output_tokens += output_tokens
            session.round_count += 1
            if session.cost_tracker:
                session.cost_tracker.record(
                    model=model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    model_pricing=session.model_pricing,
                )

        session.record_usage = record_usage

        session_holder = [session]
        start_time = time.monotonic()
        stop_hook = build_stop_hook(session_holder, start_time)

        # 1. Process AssistantMessage (original code in agent_runner)
        assistant_msg = MockAssistantMessage(
            content=[MockTextBlock(text="Hello, how can I help?")],
            model="claude-sonnet-4-5-20250929",
        )

        # Original buggy code tries to get usage from AssistantMessage
        usage = getattr(assistant_msg, "usage", None)  # Always None!
        if usage:  # This block never executes
            session.record_usage(
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
                model=assistant_msg.model,
            )

        # At this point, tracker is still empty
        assert len(tracker.entries) == 0

        # 2. Stop hook fires (via SDK hooks)
        await stop_hook({}, None, MagicMock())

        # BUG: log_summary() logged "no API calls recorded"
        # But tracker is still empty!
        assert len(tracker.entries) == 0

        # 3. ResultMessage arrives (too late!)
        result_msg = MockResultMessage(
            usage={"input_tokens": 57, "output_tokens": 4579},
            total_cost_usd=0.1667,
        )

        # Original code only logs this, doesn't record to tracker
        # log.info("ResultMessage: %d in + %d out tokens, cost=$%.4f", ...)

        # AFTER THE BUG: Still no entries in tracker
        assert len(tracker.entries) == 0, (
            "BUG: ResultMessage usage was never recorded to tracker"
        )

    @pytest.mark.asyncio
    async def test_fixed_flow_record_from_result_message(self):
        """
        Simulate the FIXED flow: Record usage from ResultMessage.

        The fix records usage when ResultMessage arrives, before Stop hook.
        """
        tracker = CostTracker("sdk_session_test")
        tracker.set_phase("agent")

        session = MagicMock(spec=SDKSession)
        session.cost_tracker = tracker
        session.total_input_tokens = 0
        session.total_output_tokens = 0
        session.round_count = 0
        session.model_pricing = MODEL_PRICING

        def record_usage(input_tokens: int, output_tokens: int, model: str):
            session.total_input_tokens += input_tokens
            session.total_output_tokens += output_tokens
            session.round_count += 1
            if session.cost_tracker:
                session.cost_tracker.record(
                    model=model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    model_pricing=session.model_pricing,
                )

        session.record_usage = record_usage

        session_holder = [session]
        start_time = time.monotonic()
        stop_hook = build_stop_hook(session_holder, start_time)

        # Track model from AssistantMessage (needed for ResultMessage)
        last_model = "claude-sonnet-4-5-20250929"

        # 1. Process AssistantMessage
        assistant_msg = MockAssistantMessage(
            content=[MockTextBlock(text="Hello, how can I help?")],
            model=last_model,
        )

        # Update last_model (but don't try to get usage)
        last_model = getattr(assistant_msg, "model", "unknown")

        # 2. ResultMessage arrives - THE FIX: record usage here
        result_msg = MockResultMessage(
            usage={"input_tokens": 57, "output_tokens": 4579},
            total_cost_usd=0.1667,
        )

        # FIX: Record usage from ResultMessage
        if result_msg.usage:
            session.record_usage(
                input_tokens=result_msg.usage.get("input_tokens", 0),
                output_tokens=result_msg.usage.get("output_tokens", 0),
                model=last_model,  # Use model from last AssistantMessage
            )

        # Now tracker has the entry
        assert len(tracker.entries) == 1
        assert tracker.total_input_tokens() == 57
        assert tracker.total_output_tokens() == 4579

        # 3. Stop hook fires - NOW it will show the correct cost
        await stop_hook({}, None, MagicMock())

        # Verify the cost is recorded
        assert len(tracker.entries) == 1
        assert tracker.total_cost() == pytest.approx(
            (57 * 3.0 + 4579 * 15.0) / 1_000_000
        )


class TestResultMessageUsageExtraction:
    """Tests for extracting usage from ResultMessage."""

    def test_usage_dict_structure(self):
        """Verify the usage dict structure in ResultMessage."""
        # Based on actual SDK output from docker logs:
        # "ResultMessage: 47 in + 13134 out tokens, cost=$0.4931"
        msg = MockResultMessage(
            usage={"input_tokens": 47, "output_tokens": 13134},
            total_cost_usd=0.4931,
        )

        assert msg.usage is not None
        assert "input_tokens" in msg.usage
        assert "output_tokens" in msg.usage

    def test_usage_can_be_none(self):
        """ResultMessage.usage can be None."""
        msg = MockResultMessage(usage=None)
        assert msg.usage is None

    def test_total_cost_can_be_none(self):
        """ResultMessage.total_cost_usd can be None."""
        msg = MockResultMessage(
            usage={"input_tokens": 100, "output_tokens": 50},
            total_cost_usd=None,
        )
        assert msg.total_cost_usd is None

    def test_usage_extraction_with_defaults(self):
        """Test safe extraction with default values."""
        msg = MockResultMessage(
            usage={"input_tokens": 100},  # Missing output_tokens
            total_cost_usd=None,
        )

        input_tokens = msg.usage.get("input_tokens", 0) if msg.usage else 0
        output_tokens = msg.usage.get("output_tokens", 0) if msg.usage else 0

        assert input_tokens == 100
        assert output_tokens == 0
