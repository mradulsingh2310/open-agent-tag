"""Tests for POST /api/v1/chat/{conversation_id}/answer endpoint.

Verifies:
- Answers are set on the PendingQuestion and the event is signalled.
- Registry entry is cleaned up after answering.
- 404 when no pending question exists.
- 403 when user has no conversation access.
- Skip flag is handled correctly.
- Orphaned questions (cancelled wait) can still be answered.
"""

from __future__ import annotations

import asyncio

import pytest
from httpx import AsyncClient

from open_agent_tag.handlers.question_registry import QuestionRegistry

from .conftest import auth_headers


@pytest.fixture(autouse=True)
def _reset_registry():
    """Reset the singleton between tests."""
    QuestionRegistry.reset()
    yield
    QuestionRegistry.reset()


class TestAnswerQuestion:
    """Tests for the /chat/{conversation_id}/answer endpoint."""

    async def test_answer_sets_values_and_signals_event(
        self, client: AsyncClient, user_factory, conversation_factory, db_session
    ):
        """Answering sets pq.answers, fires pq.event, and cleans up registry."""
        user = await user_factory()
        conv = await conversation_factory(user)

        reg = QuestionRegistry.get_instance()
        pq = reg.register(str(conv.id), [{"question": "Pick a colour"}])

        resp = await client.post(
            f"/api/v1/chat/{conv.id}/answer",
            headers=auth_headers(user.email),
            json={"answers": {"0": "blue"}, "skipped": False},
        )
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

        # Event was signalled
        assert pq.event.is_set()
        # Answers were set
        assert pq.answers == {"0": "blue"}
        assert pq.skipped is False
        # Registry entry was cleaned up
        assert reg.get(str(conv.id)) is None

    async def test_skip_sets_flag(
        self, client: AsyncClient, user_factory, conversation_factory, db_session
    ):
        """Skipping sets pq.skipped=True and cleans up registry."""
        user = await user_factory()
        conv = await conversation_factory(user)

        reg = QuestionRegistry.get_instance()
        pq = reg.register(str(conv.id), [{"question": "Optional question"}])

        resp = await client.post(
            f"/api/v1/chat/{conv.id}/answer",
            headers=auth_headers(user.email),
            json={"answers": {}, "skipped": True},
        )
        assert resp.status_code == 200
        assert pq.skipped is True
        assert pq.event.is_set()
        assert reg.get(str(conv.id)) is None

    async def test_404_when_no_pending_question(
        self, client: AsyncClient, user_factory, conversation_factory, db_session
    ):
        """Returns 404 if no pending question exists for the conversation."""
        user = await user_factory()
        conv = await conversation_factory(user)

        resp = await client.post(
            f"/api/v1/chat/{conv.id}/answer",
            headers=auth_headers(user.email),
            json={"answers": {"0": "hello"}, "skipped": False},
        )
        assert resp.status_code == 404
        assert "No pending question" in resp.json()["detail"]

    async def test_403_when_no_access(
        self, client: AsyncClient, user_factory, conversation_factory, db_session
    ):
        """Returns 403 if the user doesn't have access to the conversation."""
        owner = await user_factory()
        stranger = await user_factory()
        conv = await conversation_factory(owner)

        reg = QuestionRegistry.get_instance()
        reg.register(str(conv.id), [{"question": "secret"}])

        resp = await client.post(
            f"/api/v1/chat/{conv.id}/answer",
            headers=auth_headers(stranger.email),
            json={"answers": {"0": "hack"}, "skipped": False},
        )
        assert resp.status_code == 403

    async def test_orphaned_question_after_cancel(
        self, client: AsyncClient, user_factory, conversation_factory, db_session
    ):
        """Simulate page refresh: wait_for_answer is cancelled, then /answer is called.

        The entry should survive cancellation and the answer endpoint should
        still find it and return 200.
        """
        user = await user_factory()
        conv = await conversation_factory(user)

        reg = QuestionRegistry.get_instance()
        reg.register(str(conv.id), [{"question": "Are you there?"}])

        # Simulate agent waiting then being cancelled (page refresh)
        wait_task = asyncio.create_task(
            reg.wait_for_answer(str(conv.id))
        )
        await asyncio.sleep(0.01)
        wait_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await wait_task

        # Entry should still exist
        assert reg.get(str(conv.id)) is not None

        # Now the /answer endpoint is called (user answered after refresh)
        resp = await client.post(
            f"/api/v1/chat/{conv.id}/answer",
            headers=auth_headers(user.email),
            json={"answers": {"0": "yes I am"}, "skipped": False},
        )
        assert resp.status_code == 200

        # Registry should be cleaned up by the answer endpoint
        assert reg.get(str(conv.id)) is None

    async def test_multiple_answers_recorded(
        self, client: AsyncClient, user_factory, conversation_factory, db_session
    ):
        """Multiple answers (multi-question flow) are recorded correctly."""
        user = await user_factory()
        conv = await conversation_factory(user)

        reg = QuestionRegistry.get_instance()
        pq = reg.register(
            str(conv.id),
            [{"question": "Q1"}, {"question": "Q2"}, {"question": "Q3"}],
        )

        resp = await client.post(
            f"/api/v1/chat/{conv.id}/answer",
            headers=auth_headers(user.email),
            json={
                "answers": {"0": "answer1", "1": "answer2", "2": "answer3"},
                "skipped": False,
            },
        )
        assert resp.status_code == 200
        assert pq.answers == {"0": "answer1", "1": "answer2", "2": "answer3"}
        assert pq.event.is_set()
