"""Tests for src/open_agent_tag/handlers/question_registry.py — registry + timeout."""

from __future__ import annotations

import asyncio

import pytest

from open_agent_tag.handlers.question_registry import PendingQuestion, QuestionRegistry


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


class TestCancelledErrorHandling:
    """Verify that CancelledError preserves the registry entry.

    When the SSE stream is cancelled (e.g. page refresh), the entry must
    survive so the /answer endpoint can still find and resolve it.
    """

    @pytest.mark.asyncio
    async def test_cancelled_wait_preserves_entry(self):
        """Entry remains in registry after CancelledError."""
        reg = QuestionRegistry.get_instance()
        reg.register("ts1", [{"q": "favourite color?"}])

        task = asyncio.create_task(reg.wait_for_answer("ts1"))
        await asyncio.sleep(0.01)  # Let the task start waiting
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        # Entry must still be in the registry
        assert reg.get("ts1") is not None
        assert reg.get("ts1").questions == [{"q": "favourite color?"}]

    @pytest.mark.asyncio
    async def test_cancelled_wait_re_raises(self):
        """CancelledError propagates after preserving entry."""
        reg = QuestionRegistry.get_instance()
        reg.register("ts1", [])

        task = asyncio.create_task(reg.wait_for_answer("ts1"))
        await asyncio.sleep(0.01)
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

    @pytest.mark.asyncio
    async def test_cancelled_then_answered(self):
        """After cancellation, the entry can still be resolved externally."""
        reg = QuestionRegistry.get_instance()
        pq = reg.register("ts1", [{"q": "continue?"}])

        # Simulate agent task being cancelled (stream disconnect)
        task = asyncio.create_task(reg.wait_for_answer("ts1"))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # Simulate /answer endpoint setting answers directly
        pq_after = reg.get("ts1")
        assert pq_after is not None
        pq_after.answers = {"0": "yes"}
        pq_after.event.set()

        # Clean up (like the answer endpoint does)
        removed = reg.remove("ts1")
        assert removed is not None
        assert removed.answers == {"0": "yes"}
        assert reg.get("ts1") is None

    @pytest.mark.asyncio
    async def test_timeout_still_removes_entry(self):
        """Timeout behavior is unchanged — entry is removed."""
        reg = QuestionRegistry.get_instance()
        reg.register("ts1", [])

        result = await reg.wait_for_answer("ts1", timeout=0.05)
        assert result is None
        assert reg.get("ts1") is None

    @pytest.mark.asyncio
    async def test_normal_answer_still_removes_entry(self):
        """Normal answer flow still cleans up the entry."""
        reg = QuestionRegistry.get_instance()
        pq = reg.register("ts1", [])

        async def _answer():
            await asyncio.sleep(0.01)
            pq.answers = {"0": "done"}
            pq.event.set()

        asyncio.create_task(_answer())
        result = await reg.wait_for_answer("ts1", timeout=2.0)
        assert result is not None
        assert result.answers == {"0": "done"}
        assert reg.get("ts1") is None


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
