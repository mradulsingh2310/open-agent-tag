"""Twitter Snowflake-style 64-bit ID generator.

Layout (64 bits total):
  - 1 bit:  unused (sign bit, always 0)
  - 41 bits: milliseconds since custom epoch (2024-01-01 00:00:00 UTC)
             → ~69 years of IDs
  - 10 bits: instance id (0–1023)
  - 12 bits: per-ms sequence (0–4095)

Properties:
  - Time-ordered: IDs sort chronologically.
  - Unique across instances: instance_id differentiates generators.
  - JS-safe: fits in Number.MAX_SAFE_INTEGER (2^53 - 1) for ~285 years.
  - No coordination: each instance generates independently.
"""

from __future__ import annotations

import threading
import time

# Custom epoch: 2024-01-01T00:00:00Z in milliseconds
_EPOCH_MS = 1_704_067_200_000

_INSTANCE_BITS = 10
_SEQUENCE_BITS = 12

_MAX_INSTANCE_ID = (1 << _INSTANCE_BITS) - 1  # 1023
_MAX_SEQUENCE = (1 << _SEQUENCE_BITS) - 1  # 4095

_INSTANCE_SHIFT = _SEQUENCE_BITS  # 12
_TIMESTAMP_SHIFT = _INSTANCE_BITS + _SEQUENCE_BITS  # 22


class SnowflakeGenerator:
    """Thread-safe Snowflake ID generator.

    Usage::

        gen = SnowflakeGenerator(instance=1)
        new_id = gen.next_id()
    """

    __slots__ = ("_instance_id", "_sequence", "_last_timestamp_ms", "_lock")

    def __init__(self, instance: int = 0) -> None:
        if not 0 <= instance <= _MAX_INSTANCE_ID:
            raise ValueError(f"instance must be between 0 and {_MAX_INSTANCE_ID}, got {instance}")
        self._instance_id = instance
        self._sequence = 0
        self._last_timestamp_ms = -1
        self._lock = threading.Lock()

    def _current_ms(self) -> int:
        return int(time.time() * 1000)

    def next_id(self) -> int:
        """Generate the next unique Snowflake ID."""
        with self._lock:
            now_ms = self._current_ms()

            if now_ms < self._last_timestamp_ms:
                # Clock went backwards — wait until it catches up
                now_ms = self._last_timestamp_ms

            if now_ms == self._last_timestamp_ms:
                self._sequence = (self._sequence + 1) & _MAX_SEQUENCE
                if self._sequence == 0:
                    # Sequence exhausted for this ms — spin until next ms
                    while now_ms <= self._last_timestamp_ms:
                        now_ms = self._current_ms()
            else:
                self._sequence = 0

            self._last_timestamp_ms = now_ms

            ts = now_ms - _EPOCH_MS
            return (
                (ts << _TIMESTAMP_SHIFT) | (self._instance_id << _INSTANCE_SHIFT) | self._sequence
            )

    def __next__(self) -> int:
        """Support ``next(gen)`` syntax."""
        return self.next_id()

    def __iter__(self):
        return self
