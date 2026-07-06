"""Automatic cost tracking for Anthropic API calls."""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import anthropic

log = logging.getLogger("open_agent_tag.cost")


@dataclass
class CostEntry:
    """A single API call's token usage and cost."""

    phase: str
    model: str
    input_tokens: int
    output_tokens: int
    input_cost_usd: float
    output_cost_usd: float
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def total_cost_usd(self) -> float:
        return self.input_cost_usd + self.output_cost_usd


class CostTracker:
    """Accumulates cost entries and produces summaries."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._phase = "default"
        self._entries: list[CostEntry] = []
        self._children: list[CostTracker] = []
        self._lock = threading.Lock()

    def set_phase(self, phase: str) -> None:
        self._phase = phase

    def record(
        self,
        model: str,
        input_tokens: int,
        output_tokens: int,
        model_pricing: dict[str, dict[str, float]],
        total_cost_usd: float | None = None,
    ) -> CostEntry:
        """Record a single API call. Auto-logs per-call cost.

        Args:
            total_cost_usd: Pre-computed cost from the CLI (accounts for cache pricing).
                            If provided, used directly instead of flat per-token calculation.
        """
        if total_cost_usd is not None:
            # Use CLI-provided cost (accurate with cache pricing)
            input_cost = total_cost_usd
            output_cost = 0.0
        else:
            # Fallback: flat per-token pricing (no cache awareness)
            pricing = model_pricing.get(model, {})
            input_cost = input_tokens * pricing.get("input", 0) / 1_000_000
            output_cost = output_tokens * pricing.get("output", 0) / 1_000_000

        entry = CostEntry(
            phase=self._phase,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            input_cost_usd=input_cost,
            output_cost_usd=output_cost,
        )

        with self._lock:
            self._entries.append(entry)

        log.info(
            "[%s/%s] %s: %d in + %d out = %d tokens | $%.4f",
            self.name,
            entry.phase,
            model,
            input_tokens,
            output_tokens,
            entry.total_tokens,
            entry.total_cost_usd,
        )
        return entry

    def add_child(self, child: CostTracker) -> None:
        with self._lock:
            self._children.append(child)

    @property
    def entries(self) -> list[CostEntry]:
        return list(self._entries)

    def total_input_tokens(self, *, include_children: bool = True) -> int:
        own = sum(e.input_tokens for e in self._entries)
        if include_children:
            own += sum(c.total_input_tokens() for c in self._children)
        return own

    def total_output_tokens(self, *, include_children: bool = True) -> int:
        own = sum(e.output_tokens for e in self._entries)
        if include_children:
            own += sum(c.total_output_tokens() for c in self._children)
        return own

    def total_cost(self, *, include_children: bool = True) -> float:
        own = sum(e.total_cost_usd for e in self._entries)
        if include_children:
            own += sum(c.total_cost() for c in self._children)
        return own

    def entries_by_phase(self) -> dict[str, list[CostEntry]]:
        grouped: dict[str, list[CostEntry]] = defaultdict(list)
        for e in self._entries:
            grouped[e.phase].append(e)
        return dict(grouped)

    def summary_by_model(self, *, include_children: bool = True) -> dict[str, dict[str, int | float]]:
        """Aggregate tokens and cost grouped by model (includes children).

        Returns {model: {"input_tokens": ..., "output_tokens": ..., "cost_usd": ..., "calls": ...}}.
        """
        agg: dict[str, dict[str, int | float]] = defaultdict(
            lambda: {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "calls": 0}
        )
        for e in self._entries:
            agg[e.model]["input_tokens"] += e.input_tokens
            agg[e.model]["output_tokens"] += e.output_tokens
            agg[e.model]["cost_usd"] += e.total_cost_usd
            agg[e.model]["calls"] += 1
        if include_children:
            for child in self._children:
                for model, stats in child.summary_by_model().items():
                    agg[model]["input_tokens"] += stats["input_tokens"]
                    agg[model]["output_tokens"] += stats["output_tokens"]
                    agg[model]["cost_usd"] += stats["cost_usd"]
                    agg[model]["calls"] += stats["calls"]
        return dict(agg)

    def log_summary(self) -> None:
        """Log a full cost breakdown."""
        if not self._entries and not self._children:
            log.info("COST SUMMARY: %s — no API calls recorded", self.name)
            return

        sep = "=" * 60
        log.info(sep)
        log.info("COST SUMMARY: %s", self.name)
        log.info(sep)

        own_cost = 0.0
        for phase, entries in self.entries_by_phase().items():
            calls = len(entries)
            inp = sum(e.input_tokens for e in entries)
            out = sum(e.output_tokens for e in entries)
            cost = sum(e.total_cost_usd for e in entries)
            own_cost += cost
            log.info(
                "  %-20s %d calls | %d in + %d out tokens | $%.4f",
                phase,
                calls,
                inp,
                out,
                cost,
            )

        children_cost = 0.0
        for child in self._children:
            child_total = child.total_cost()
            child_tokens = child.total_input_tokens() + child.total_output_tokens()
            children_cost += child_total
            log.info(
                "  %-20s (child: %s) | %d tokens | $%.4f",
                "nested_agent",
                child.name,
                child_tokens,
                child_total,
            )

        log.info("-" * 60)
        total_in = self.total_input_tokens()
        total_out = self.total_output_tokens()
        grand_total = own_cost + children_cost
        log.info(
            "  TOTAL: %d in + %d out tokens | $%.4f (own: $%.4f + children: $%.4f)",
            total_in,
            total_out,
            grand_total,
            own_cost,
            children_cost,
        )
        log.info(sep)


class TrackedMessages:
    """Wraps client.messages to intercept create() and record costs."""

    def __init__(
        self,
        original_messages: Any,
        tracker: CostTracker,
        model_pricing: dict[str, dict[str, float]],
    ) -> None:
        self._original = original_messages
        self._tracker = tracker
        self._model_pricing = model_pricing

    async def create(self, **kwargs: Any) -> Any:
        response = await self._original.create(**kwargs)
        model = kwargs.get("model", "unknown")
        self._tracker.record(
            model=model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            model_pricing=self._model_pricing,
        )
        return response

    def __getattr__(self, name: str) -> Any:
        return getattr(self._original, name)


class TrackedAnthropic:
    """Wraps AsyncAnthropic with automatic cost tracking on messages.create()."""

    def __init__(
        self,
        *,
        api_key: str,
        tracker: CostTracker,
        model_pricing: dict[str, dict[str, float]],
        proxy_port: int | None = None,
        base_url: str | None = None,
    ) -> None:
        if base_url is None and proxy_port is not None:
            base_url = f"http://127.0.0.1:{proxy_port}"
        kwargs: dict[str, Any] = {"api_key": api_key}
        if base_url is not None:
            kwargs["base_url"] = base_url
        self._inner = anthropic.AsyncAnthropic(**kwargs)
        self._tracker = tracker
        self._model_pricing = model_pricing
        self.messages = TrackedMessages(
            self._inner.messages,
            tracker,
            model_pricing,
        )

    @property
    def tracker(self) -> CostTracker:
        return self._tracker

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
