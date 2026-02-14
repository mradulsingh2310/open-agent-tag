"""Shared data models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class QueuedMessage:
    text: str
    user_id: str
    ts: str
    channel: str
    received_at: datetime = field(default_factory=datetime.utcnow)


@dataclass
class AgentCheckpoint:
    messages: list[dict[str, Any]]
    round_num: int
    original_query: str
    thread_context: list[dict[str, str]] | None = None
