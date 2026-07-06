"""Tests for open_agent_tag.cost_tracker."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from open_agent_tag.common.cost import CostEntry, CostTracker, TrackedAnthropic, TrackedMessages

PRICING = {
    "claude-haiku-4-5-20251001": {"input": 1.0, "output": 5.0},
    "claude-sonnet-4-5-20250929": {"input": 3.0, "output": 15.0},
}


# ── CostEntry ──────────────────────────────────────────────────────────


class TestCostEntry:
    def test_total_tokens(self):
        e = CostEntry(
            phase="test",
            model="m",
            input_tokens=100,
            output_tokens=50,
            input_cost_usd=0.01,
            output_cost_usd=0.02,
        )
        assert e.total_tokens == 150

    def test_total_cost(self):
        e = CostEntry(
            phase="test",
            model="m",
            input_tokens=100,
            output_tokens=50,
            input_cost_usd=0.01,
            output_cost_usd=0.02,
        )
        assert e.total_cost_usd == pytest.approx(0.03)


# ── CostTracker ────────────────────────────────────────────────────────


class TestCostTracker:
    def test_record_accumulates_entries(self):
        tracker = CostTracker("test")
        tracker.set_phase("phase1")
        tracker.record("claude-haiku-4-5-20251001", 1000, 200, PRICING)
        tracker.record("claude-haiku-4-5-20251001", 500, 100, PRICING)

        assert tracker.total_input_tokens() == 1500
        assert tracker.total_output_tokens() == 300
        assert tracker.total_cost() == pytest.approx((1500 * 1.0 + 300 * 5.0) / 1_000_000)

    def test_entries_by_phase(self):
        tracker = CostTracker("test")
        tracker.set_phase("triage")
        tracker.record("claude-haiku-4-5-20251001", 100, 50, PRICING)
        tracker.set_phase("generation")
        tracker.record("claude-sonnet-4-5-20250929", 200, 100, PRICING)
        tracker.record("claude-sonnet-4-5-20250929", 300, 150, PRICING)

        by_phase = tracker.entries_by_phase()
        assert len(by_phase["triage"]) == 1
        assert len(by_phase["generation"]) == 2

    def test_child_tracker_rolled_up(self):
        parent = CostTracker("parent")
        parent.set_phase("main")
        parent.record("claude-sonnet-4-5-20250929", 1000, 500, PRICING)

        child = CostTracker("child")
        child.set_phase("agent")
        child.record("claude-haiku-4-5-20251001", 200, 100, PRICING)
        parent.add_child(child)

        # With children
        assert parent.total_input_tokens(include_children=True) == 1200
        assert parent.total_output_tokens(include_children=True) == 600

        # Without children
        assert parent.total_input_tokens(include_children=False) == 1000
        assert parent.total_output_tokens(include_children=False) == 500

        # Cost with children
        own_cost = (1000 * 3.0 + 500 * 15.0) / 1_000_000
        child_cost = (200 * 1.0 + 100 * 5.0) / 1_000_000
        assert parent.total_cost(include_children=True) == pytest.approx(own_cost + child_cost)
        assert parent.total_cost(include_children=False) == pytest.approx(own_cost)

    def test_unknown_model_zero_cost(self):
        tracker = CostTracker("test")
        entry = tracker.record("unknown-model", 1000, 500, PRICING)
        assert entry.input_cost_usd == 0.0
        assert entry.output_cost_usd == 0.0
        assert tracker.total_cost() == 0.0

    def test_log_summary_no_entries(self):
        """Empty tracker doesn't crash."""
        tracker = CostTracker("empty")
        tracker.log_summary()  # Should not raise

    def test_log_summary_with_entries(self):
        """Tracker with entries logs without error."""
        tracker = CostTracker("test")
        tracker.set_phase("triage")
        tracker.record("claude-haiku-4-5-20251001", 100, 50, PRICING)
        tracker.log_summary()  # Should not raise

    def test_log_summary_with_children(self):
        """Tracker with children logs without error."""
        parent = CostTracker("parent")
        parent.set_phase("main")
        parent.record("claude-sonnet-4-5-20250929", 1000, 500, PRICING)

        child = CostTracker("child")
        child.set_phase("agent")
        child.record("claude-haiku-4-5-20251001", 200, 100, PRICING)
        parent.add_child(child)

        parent.log_summary()  # Should not raise

    def test_entries_returns_copy(self):
        tracker = CostTracker("test")
        tracker.record("claude-haiku-4-5-20251001", 100, 50, PRICING)
        entries = tracker.entries
        entries.clear()
        assert len(tracker.entries) == 1  # original unaffected


# ── TrackedMessages ────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestTrackedMessages:
    async def test_create_records_usage(self):
        mock_response = MagicMock()
        mock_response.usage.input_tokens = 500
        mock_response.usage.output_tokens = 100

        mock_original = MagicMock()
        mock_original.create = AsyncMock(return_value=mock_response)

        tracker = CostTracker("test")
        tracker.set_phase("test_phase")
        messages = TrackedMessages(mock_original, tracker, PRICING)

        result = await messages.create(model="claude-haiku-4-5-20251001", max_tokens=1024)

        assert result is mock_response
        assert len(tracker.entries) == 1
        assert tracker.entries[0].input_tokens == 500
        assert tracker.entries[0].output_tokens == 100
        assert tracker.entries[0].phase == "test_phase"

    async def test_forwards_other_attrs(self):
        mock_original = MagicMock()
        mock_original.some_method.return_value = "forwarded"

        tracker = CostTracker("test")
        messages = TrackedMessages(mock_original, tracker, PRICING)

        assert messages.some_method() == "forwarded"


# ── TrackedAnthropic ───────────────────────────────────────────────────


class TestTrackedAnthropic:
    def test_tracker_property(self):
        tracker = CostTracker("test")
        client = TrackedAnthropic(
            api_key="test-key",
            tracker=tracker,
            model_pricing=PRICING,
        )
        assert client.tracker is tracker

    def test_messages_is_tracked(self):
        tracker = CostTracker("test")
        client = TrackedAnthropic(
            api_key="test-key",
            tracker=tracker,
            model_pricing=PRICING,
        )
        assert isinstance(client.messages, TrackedMessages)
