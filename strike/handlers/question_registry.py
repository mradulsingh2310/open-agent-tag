"""Registry for pending interactive questions awaiting user response.

The MCP tool handler registers a PendingQuestion, then awaits its event.
Slack action handlers resolve the event when the user submits or skips.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("strike.question_registry")

_DEFAULT_TIMEOUT = 600  # 10 minutes
_REMINDER_DELAY = 420   # 7 minutes


@dataclass
class PendingQuestion:
    """State for a single pending question interaction."""

    thread_ts: str
    questions: list[dict[str, Any]]
    event: asyncio.Event = field(default_factory=asyncio.Event)
    answers: dict[str, Any] = field(default_factory=dict)
    message_ts: str = ""
    channel: str = ""
    skipped: bool = False


class QuestionRegistry:
    """Singleton registry mapping thread_ts → PendingQuestion."""

    _instance: QuestionRegistry | None = None

    def __init__(self) -> None:
        self._pending: dict[str, PendingQuestion] = {}

    @classmethod
    def get_instance(cls) -> QuestionRegistry:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset(cls) -> None:
        """Reset singleton — for testing only."""
        cls._instance = None

    def register(
        self,
        thread_ts: str,
        questions: list[dict[str, Any]],
        message_ts: str = "",
        channel: str = "",
    ) -> PendingQuestion:
        pq = PendingQuestion(
            thread_ts=thread_ts,
            questions=questions,
            message_ts=message_ts,
            channel=channel,
        )
        self._pending[thread_ts] = pq
        return pq

    def get(self, thread_ts: str) -> PendingQuestion | None:
        return self._pending.get(thread_ts)

    def remove(self, thread_ts: str) -> PendingQuestion | None:
        return self._pending.pop(thread_ts, None)

    async def wait_for_answer(
        self,
        thread_ts: str,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> PendingQuestion | None:
        """Block until the user submits/skips or timeout expires.

        Returns the PendingQuestion with answers populated, or None on timeout.
        The entry is always removed from the registry after this call.
        """
        pq = self._pending.get(thread_ts)
        if pq is None:
            return None

        try:
            await asyncio.wait_for(pq.event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            log.info("Question timed out for thread %s", thread_ts)
            self._pending.pop(thread_ts, None)
            return None

        self._pending.pop(thread_ts, None)
        return pq

    def schedule_reminder(
        self,
        thread_ts: str,
        channel: str,
        client: Any,
        delay: float = _REMINDER_DELAY,
    ) -> asyncio.Task:
        """Schedule a reminder message if the question is still pending after delay."""

        async def _remind() -> None:
            await asyncio.sleep(delay)
            pq = self._pending.get(thread_ts)
            if pq is None or pq.event.is_set():
                return
            try:
                await client.chat_postMessage(
                    channel=channel,
                    thread_ts=thread_ts,
                    text=":bell: Friendly reminder — I still have some questions waiting for you above whenever you get a chance.",
                )
            except Exception:
                log.debug("Failed to send question reminder", exc_info=True)

        return asyncio.create_task(_remind())
