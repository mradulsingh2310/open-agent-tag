"""Tests for strike/common/models.py - QueuedMessage and AgentCheckpoint."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import patch

import pytest

from strike.common.models import QueuedMessage, AgentCheckpoint


class TestQueuedMessage:
    """Tests for the QueuedMessage dataclass."""

    def test_basic_creation(self):
        msg = QueuedMessage(
            text="hello world",
            user_id="U12345",
            ts="1234567890.123456",
            channel="C12345",
        )
        assert msg.text == "hello world"
        assert msg.user_id == "U12345"
        assert msg.ts == "1234567890.123456"
        assert msg.channel == "C12345"

    def test_received_at_default(self):
        before = datetime.utcnow()
        msg = QueuedMessage(
            text="test",
            user_id="U1",
            ts="1.1",
            channel="C1",
        )
        after = datetime.utcnow()
        assert before <= msg.received_at <= after

    def test_received_at_custom(self):
        custom_time = datetime(2025, 6, 20, 15, 30, 45)
        msg = QueuedMessage(
            text="test",
            user_id="U1",
            ts="1.1",
            channel="C1",
            received_at=custom_time,
        )
        assert msg.received_at == custom_time

    def test_equality(self):
        fixed_time = datetime(2025, 1, 15, 12, 0, 0)
        msg1 = QueuedMessage(
            text="a", user_id="U1", ts="1.1", channel="C1", received_at=fixed_time
        )
        msg2 = QueuedMessage(
            text="a", user_id="U1", ts="1.1", channel="C1", received_at=fixed_time
        )
        msg3 = QueuedMessage(
            text="b", user_id="U1", ts="1.1", channel="C1", received_at=fixed_time
        )
        assert msg1 == msg2
        assert msg1 != msg3

    def test_special_characters_in_text(self):
        msg = QueuedMessage(
            text="Hello <@U12345>! Check `code` and *bold*",
            user_id="U1",
            ts="1.1",
            channel="C1",
        )
        assert "<@U12345>" in msg.text
        assert "`code`" in msg.text

    def test_empty_text(self):
        msg = QueuedMessage(text="", user_id="U1", ts="1.1", channel="C1")
        assert msg.text == ""

    def test_multiline_text(self):
        msg = QueuedMessage(
            text="line1\nline2\nline3",
            user_id="U1",
            ts="1.1",
            channel="C1",
        )
        assert "\n" in msg.text
        assert msg.text.count("\n") == 2

    def test_large_text(self):
        large_text = "x" * 10000
        msg = QueuedMessage(
            text=large_text,
            user_id="U1",
            ts="1.1",
            channel="C1",
        )
        assert len(msg.text) == 10000


class TestAgentCheckpoint:
    """Tests for the AgentCheckpoint dataclass."""

    def test_basic_creation(self):
        checkpoint = AgentCheckpoint(
            messages=[{"role": "user", "content": "hello"}],
            round_num=1,
            original_query="hello",
        )
        assert checkpoint.messages == [{"role": "user", "content": "hello"}]
        assert checkpoint.round_num == 1
        assert checkpoint.original_query == "hello"
        assert checkpoint.thread_context is None

    def test_with_thread_context(self):
        thread_context = [
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "first response"},
        ]
        checkpoint = AgentCheckpoint(
            messages=[{"role": "user", "content": "hello"}],
            round_num=2,
            original_query="hello",
            thread_context=thread_context,
        )
        assert checkpoint.thread_context == thread_context
        assert len(checkpoint.thread_context) == 2

    def test_empty_messages(self):
        checkpoint = AgentCheckpoint(
            messages=[],
            round_num=0,
            original_query="",
        )
        assert checkpoint.messages == []
        assert checkpoint.round_num == 0

    def test_complex_messages(self):
        messages = [
            {"role": "user", "content": "query"},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "response"},
                    {"type": "tool_use", "name": "bash", "input": {"cmd": "ls"}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "xxx", "content": "output"},
                ],
            },
        ]
        checkpoint = AgentCheckpoint(
            messages=messages,
            round_num=3,
            original_query="query",
        )
        assert len(checkpoint.messages) == 3
        assert checkpoint.messages[1]["content"][1]["name"] == "bash"

    def test_round_num_zero(self):
        checkpoint = AgentCheckpoint(
            messages=[],
            round_num=0,
            original_query="test",
        )
        assert checkpoint.round_num == 0

    def test_large_round_num(self):
        checkpoint = AgentCheckpoint(
            messages=[],
            round_num=999,
            original_query="test",
        )
        assert checkpoint.round_num == 999

    def test_thread_context_empty_list(self):
        checkpoint = AgentCheckpoint(
            messages=[],
            round_num=1,
            original_query="test",
            thread_context=[],
        )
        assert checkpoint.thread_context == []

    def test_equality(self):
        cp1 = AgentCheckpoint(
            messages=[{"role": "user", "content": "a"}],
            round_num=1,
            original_query="a",
        )
        cp2 = AgentCheckpoint(
            messages=[{"role": "user", "content": "a"}],
            round_num=1,
            original_query="a",
        )
        cp3 = AgentCheckpoint(
            messages=[{"role": "user", "content": "b"}],
            round_num=1,
            original_query="a",
        )
        assert cp1 == cp2
        assert cp1 != cp3


class TestModelsIntegration:
    """Integration tests combining QueuedMessage and AgentCheckpoint."""

    def test_message_to_checkpoint_flow(self):
        msg = QueuedMessage(
            text="implement auth",
            user_id="U12345",
            ts="1234567890.123456",
            channel="C12345",
        )

        checkpoint = AgentCheckpoint(
            messages=[{"role": "user", "content": msg.text}],
            round_num=1,
            original_query=msg.text,
        )

        assert checkpoint.original_query == msg.text
        assert checkpoint.messages[0]["content"] == "implement auth"

    def test_multiple_queued_messages_to_checkpoint(self):
        messages = [
            QueuedMessage(text="first", user_id="U1", ts="1.1", channel="C1"),
            QueuedMessage(text="second", user_id="U1", ts="2.2", channel="C1"),
            QueuedMessage(text="third", user_id="U1", ts="3.3", channel="C1"),
        ]

        thread_context = [{"role": "user", "content": m.text} for m in messages]

        checkpoint = AgentCheckpoint(
            messages=[{"role": "user", "content": "new query"}],
            round_num=4,
            original_query="new query",
            thread_context=thread_context,
        )

        assert len(checkpoint.thread_context) == 3
        assert checkpoint.thread_context[0]["content"] == "first"
