"""Per-thread session tracking with message queues and checkpoints."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from strike.common.models import AgentCheckpoint, QueuedMessage

if TYPE_CHECKING:
    pass

log = logging.getLogger("strike.session")


class AgentSessionManager:
    _instance: AgentSessionManager | None = None

    def __new__(cls) -> AgentSessionManager:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._active_tasks: dict[str, asyncio.Task] = {}
            cls._instance._message_queues: dict[str, list[QueuedMessage]] = {}
            cls._instance._checkpoints: dict[str, AgentCheckpoint] = {}
            cls._instance._lock = asyncio.Lock()
        return cls._instance

    async def is_active(self, thread_ts: str) -> bool:
        async with self._lock:
            task = self._active_tasks.get(thread_ts)
            return task is not None and not task.done()

    async def enqueue(self, thread_ts: str, message: QueuedMessage) -> int:
        async with self._lock:
            if thread_ts not in self._message_queues:
                self._message_queues[thread_ts] = []
            self._message_queues[thread_ts].append(message)
            return len(self._message_queues[thread_ts])

    async def dequeue_all(self, thread_ts: str) -> list[QueuedMessage]:
        async with self._lock:
            return self._message_queues.pop(thread_ts, [])

    async def save_checkpoint(
        self, thread_ts: str, checkpoint: AgentCheckpoint
    ) -> None:
        async with self._lock:
            self._checkpoints[thread_ts] = checkpoint

    async def load_checkpoint(self, thread_ts: str) -> AgentCheckpoint | None:
        async with self._lock:
            return self._checkpoints.get(thread_ts)

    async def clear_checkpoint(self, thread_ts: str) -> None:
        async with self._lock:
            self._checkpoints.pop(thread_ts, None)

    def register_session(self, thread_ts: str, task: asyncio.Task) -> None:
        self._active_tasks[thread_ts] = task

    async def unregister_session(self, thread_ts: str) -> None:
        async with self._lock:
            self._active_tasks.pop(thread_ts, None)
            self._message_queues.pop(thread_ts, None)
            self._checkpoints.pop(thread_ts, None)


def get_session_manager() -> AgentSessionManager:
    return AgentSessionManager()
