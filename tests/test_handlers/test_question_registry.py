"""Tests for strike/handlers/question_registry.py — registry + timeout."""

from __future__ import annotations

import asyncio

import pytest

from strike.handlers.question_registry import PendingQuestion, QuestionRegistry


@pytest.fixture(autouse=True)
def _reset_registry():
    """Reset the singleton between tests."""
    QuestionRegistry.reset()
    yield
    QuestionRegistry.reset()


class TestPendingQuestion:

    def test_defaults(self):
        pq = PendingQuestion(thread_ts="123", questions=[])
        assert pq.answers == {}
        assert pq.skipped is False
        assert not pq.event.is_set()

    def test_event_can_be_set(self):
        pq = PendingQuestion(thread_ts="123", questions=[])
        pq.event.set()
        assert pq.event.is_set()


class TestQuestionRegistry:

    def test_singleton(self):
        r1 = QuestionRegistry.get_instance()
        r2 = QuestionRegistry.get_instance()
        assert r1 is r2

    def test_register_and_get(self):
        reg = QuestionRegistry.get_instance()
        pq = reg.register("ts1", [{"q": "hello"}], message_ts="msg1", channel="C1")
        assert pq.thread_ts == "ts1"
        assert reg.get("ts1") is pq

    def test_get_nonexistent(self):
        reg = QuestionRegistry.get_instance()
        assert reg.get("missing") is None

    def test_remove(self):
        reg = QuestionRegistry.get_instance()
        reg.register("ts1", [])
        removed = reg.remove("ts1")
        assert removed is not None
        assert reg.get("ts1") is None

    def test_remove_nonexistent(self):
        reg = QuestionRegistry.get_instance()
        assert reg.remove("missing") is None


class TestWaitForAnswer:

    @pytest.mark.asyncio
    async def test_returns_pq_on_answer(self):
        reg = QuestionRegistry.get_instance()
        pq = reg.register("ts1", [{"q": "test"}])

        async def _answer():
            await asyncio.sleep(0.01)
            pq.answers = {"0": "yes"}
            pq.event.set()

        asyncio.create_task(_answer())
        result = await reg.wait_for_answer("ts1", timeout=2.0)
        assert result is not None
        assert result.answers == {"0": "yes"}
        # Entry should be removed
        assert reg.get("ts1") is None

    @pytest.mark.asyncio
    async def test_returns_none_on_timeout(self):
        reg = QuestionRegistry.get_instance()
        reg.register("ts1", [])
        result = await reg.wait_for_answer("ts1", timeout=0.05)
        assert result is None
        assert reg.get("ts1") is None

    @pytest.mark.asyncio
    async def test_returns_none_for_missing_thread(self):
        reg = QuestionRegistry.get_instance()
        result = await reg.wait_for_answer("missing", timeout=0.05)
        assert result is None

    @pytest.mark.asyncio
    async def test_skipped_flag_preserved(self):
        reg = QuestionRegistry.get_instance()
        pq = reg.register("ts1", [])

        async def _skip():
            await asyncio.sleep(0.01)
            pq.skipped = True
            pq.event.set()

        asyncio.create_task(_skip())
        result = await reg.wait_for_answer("ts1", timeout=2.0)
        assert result is not None
        assert result.skipped is True


class TestScheduleReminder:

    @pytest.mark.asyncio
    async def test_reminder_sent_when_still_pending(self):
        reg = QuestionRegistry.get_instance()
        reg.register("ts1", [], channel="C1")

        calls = []

        class MockClient:
            async def chat_postMessage(self, **kwargs):
                calls.append(kwargs)

        task = reg.schedule_reminder("ts1", "C1", MockClient(), delay=0.01)
        await asyncio.sleep(0.05)
        assert len(calls) == 1
        assert ":bell:" in calls[0]["text"]

    @pytest.mark.asyncio
    async def test_reminder_skipped_when_already_answered(self):
        reg = QuestionRegistry.get_instance()
        pq = reg.register("ts1", [], channel="C1")
        pq.event.set()  # Already answered

        calls = []

        class MockClient:
            async def chat_postMessage(self, **kwargs):
                calls.append(kwargs)

        task = reg.schedule_reminder("ts1", "C1", MockClient(), delay=0.01)
        await asyncio.sleep(0.05)
        assert len(calls) == 0
