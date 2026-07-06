"""Interrupt manager for mid-execution user messages.

When a user sends a new message while the agent is running tools, the
interrupt is stored here and injected as the tool result at the next
PreToolUse checkpoint via sdk_hooks.build_interrupt_guard().
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PendingInterrupt:
    message: str
    channel: str
    thread_ts: str


class InterruptManager:
    def __init__(self) -> None:
        self._pending: dict[str, PendingInterrupt] = {}

    def set_interrupt(self, thread_ts: str, message: str, channel: str) -> None:
        self._pending[thread_ts] = PendingInterrupt(
            message=message, channel=channel, thread_ts=thread_ts
        )

    def get_interrupt(self, thread_ts: str) -> PendingInterrupt | None:
        return self._pending.get(thread_ts)

    def clear(self, thread_ts: str) -> None:
        self._pending.pop(thread_ts, None)


interrupt_manager = InterruptManager()
