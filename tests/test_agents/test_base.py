"""Tests for open_agent_tag.agents.base — AgentBase utility methods."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from open_agent_tag.agents.base import AgentBase
from open_agent_tag.common.config import Settings
from open_agent_tag.common.cost import CostTracker


class TestCreateTrackedClient:
    def test_creates_tracked_anthropic(self):
        config = MagicMock()
        config.anthropic_api_key = "test-key"
        config.model_pricing = {"claude-sonnet-4-6": {"input": 3.0, "output": 15.0}}
        tracker = CostTracker("test")

        with patch("open_agent_tag.agents.base.TrackedAnthropic") as MockTracked:
            AgentBase.create_tracked_client(config, tracker)

            MockTracked.assert_called_once_with(
                api_key="test-key",
                tracker=tracker,
                model_pricing=config.model_pricing,
            )


class TestBuildMessages:
    def test_simple_query(self):
        messages = AgentBase.build_messages("What is the status?")
        assert len(messages) == 1
        assert messages[0]["role"] == "user"
        assert messages[0]["content"] == "What is the status?"

    def test_with_thread_context(self):
        thread_context = [
            {"role": "user", "content": "First question"},
            {"role": "assistant", "content": "First answer"},
            {"role": "user", "content": "Follow up"},
            {"role": "assistant", "content": "Follow up answer"},
        ]
        messages = AgentBase.build_messages("Third question", thread_context)

        assert len(messages) == 5
        assert messages[0]["role"] == "user"
        assert messages[0]["content"] == "First question"
        assert messages[1]["role"] == "assistant"
        assert messages[2]["role"] == "user"
        assert messages[3]["role"] == "assistant"
        assert messages[4]["role"] == "user"
        assert messages[4]["content"] == "Third question"

    def test_empty_thread_context(self):
        messages = AgentBase.build_messages("Query", thread_context=[])
        assert len(messages) == 1


class TestExtractText:
    def test_single_text_block(self):
        response = MagicMock()
        text_block = MagicMock()
        text_block.text = "Here is the answer"
        response.content = [text_block]

        result = AgentBase.extract_text(response)
        assert result == "Here is the answer"

    def test_multiple_text_blocks(self):
        response = MagicMock()
        block1 = MagicMock()
        block1.text = "First part"
        block2 = MagicMock()
        block2.text = "Second part"
        response.content = [block1, block2]

        result = AgentBase.extract_text(response)
        assert result == "First part\nSecond part"

    def test_no_text_blocks(self):
        response = MagicMock()
        response.content = []

        result = AgentBase.extract_text(response)
        assert result == ""

    def test_mixed_blocks(self):
        """Tool use blocks don't have text attr, should be skipped."""
        response = MagicMock()
        text_block = MagicMock()
        text_block.text = "Some text"
        tool_block = MagicMock(spec=[])  # No text attr
        response.content = [text_block, tool_block]

        result = AgentBase.extract_text(response)
        assert result == "Some text"


class TestEmitMetrics:
    def test_emits_all_metrics(self):
        tracker = CostTracker("test")
        tracker.set_phase("main")
        pricing = {"claude-sonnet-4-6": {"input": 3.0, "output": 15.0}}
        tracker.record("claude-sonnet-4-6", 1000, 500, pricing)

        with patch("open_agent_tag.agents.base.get_instruments") as mock_get:
            mock_duration = MagicMock()
            mock_rounds = MagicMock()
            mock_tokens_in = MagicMock()
            mock_tokens_out = MagicMock()
            mock_cost_in = MagicMock()
            mock_cost_out = MagicMock()
            mock_cost_total = MagicMock()

            mock_get.return_value = {
                "agent_duration": mock_duration,
                "agent_rounds": mock_rounds,
                "tokens_input": mock_tokens_in,
                "tokens_output": mock_tokens_out,
                "cost_input": mock_cost_in,
                "cost_output": mock_cost_out,
                "cost_total": mock_cost_total,
            }

            import time

            start = time.monotonic()
            AgentBase.emit_metrics(tracker, start, 3)

            mock_duration.record.assert_called_once()
            mock_rounds.record.assert_called_once_with(3)
            mock_tokens_in.add.assert_called_once_with(1000)
            mock_tokens_out.add.assert_called_once_with(500)
            mock_cost_in.add.assert_called_once()
            mock_cost_out.add.assert_called_once()
            mock_cost_total.add.assert_called_once()

    def test_no_instruments_no_crash(self):
        tracker = CostTracker("test")
        with patch("open_agent_tag.agents.base.get_instruments") as mock_get:
            mock_get.return_value = {
                "agent_duration": None,
                "agent_rounds": None,
                "tokens_input": None,
                "tokens_output": None,
                "cost_input": None,
                "cost_output": None,
                "cost_total": None,
            }

            import time

            start = time.monotonic()
            AgentBase.emit_metrics(tracker, start, 1)  # Should not raise


class TestIncrementQueryCounter:
    def test_increments_counter(self):
        with patch("open_agent_tag.agents.base.get_instruments") as mock_get:
            mock_counter = MagicMock()
            mock_get.return_value = {"query_count": mock_counter}

            AgentBase.increment_query_counter()

            mock_counter.add.assert_called_once_with(1)

    def test_no_counter_no_crash(self):
        with patch("open_agent_tag.agents.base.get_instruments") as mock_get:
            mock_get.return_value = {"query_count": None}

            AgentBase.increment_query_counter()  # Should not raise


class TestIncrementErrorCounter:
    def test_increments_error_counter(self):
        with patch("open_agent_tag.agents.base.get_instruments") as mock_get:
            mock_counter = MagicMock()
            mock_get.return_value = {"query_errors": mock_counter}

            AgentBase.increment_error_counter()

            mock_counter.add.assert_called_once_with(1)

    def test_no_counter_no_crash(self):
        with patch("open_agent_tag.agents.base.get_instruments") as mock_get:
            mock_get.return_value = {"query_errors": None}

            AgentBase.increment_error_counter()  # Should not raise
