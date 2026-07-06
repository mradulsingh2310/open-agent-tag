"""Base utilities for agents — shared patterns without enforcing loop structure."""

from __future__ import annotations

import time
from typing import Any

from open_agent_tag.common.config import Settings
from open_agent_tag.common.cost import CostTracker, TrackedAnthropic
from open_agent_tag.infra.telemetry import get_instruments


class AgentBase:
    """Shared utilities for agent implementations.

    This class provides common functionality like client setup, message building,
    and metrics emission, but does NOT implement the agent loop itself. Each agent
    is responsible for its own loop logic.
    """

    @staticmethod
    def create_tracked_client(
        config: Settings,
        tracker: CostTracker,
    ) -> TrackedAnthropic:
        """Create an Anthropic client with cost tracking.

        Args:
            config: Application settings with API key and pricing.
            tracker: Cost tracker for recording token usage.

        Returns:
            TrackedAnthropic client ready to use.
        """
        return TrackedAnthropic(
            api_key=config.anthropic_api_key,
            tracker=tracker,
            model_pricing=config.model_pricing,
        )

    @staticmethod
    def build_messages(
        query: str,
        thread_context: list[dict[str, str]] | None = None,
    ) -> list[dict[str, Any]]:
        """Build the initial messages list with optional thread context.

        Args:
            query: The user's question.
            thread_context: Optional previous Q&A pairs from conversation history.

        Returns:
            List of message dicts ready for Claude API.
        """
        messages: list[dict[str, Any]] = []

        # Add thread context first
        if thread_context:
            for entry in thread_context:
                messages.append({"role": entry["role"], "content": entry["content"]})

        # Add the current query
        messages.append({"role": "user", "content": query})

        return messages

    @staticmethod
    def extract_text(response) -> str:
        """Extract text content from a Claude response.

        Args:
            response: The response object from Claude API.

        Returns:
            Concatenated text from all text blocks, or empty string if none.
        """
        parts = []
        for block in response.content:
            if hasattr(block, "text"):
                parts.append(block.text)
        return "\n".join(parts) if parts else ""

    @staticmethod
    def emit_metrics(
        tracker: CostTracker,
        start_time: float,
        round_count: int,
    ) -> None:
        """Emit telemetry metrics for agent execution.

        Args:
            tracker: Cost tracker with recorded entries.
            start_time: The time.monotonic() value when agent started.
            round_count: Number of rounds completed.
        """
        instruments = get_instruments()
        if not instruments["agent_duration"]:
            return

        elapsed_ms = (time.monotonic() - start_time) * 1000
        entries = tracker.entries
        input_cost = sum(e.input_cost_usd for e in entries)
        output_cost = sum(e.output_cost_usd for e in entries)

        instruments["agent_duration"].record(elapsed_ms)
        instruments["agent_rounds"].record(round_count)
        instruments["tokens_input"].add(tracker.total_input_tokens(include_children=False))
        instruments["tokens_output"].add(tracker.total_output_tokens(include_children=False))
        instruments["cost_input"].add(input_cost)
        instruments["cost_output"].add(output_cost)
        instruments["cost_total"].add(input_cost + output_cost)

    @staticmethod
    def increment_query_counter() -> None:
        """Increment the query counter metric."""
        instruments = get_instruments()
        if instruments["query_count"]:
            instruments["query_count"].add(1)

    @staticmethod
    def increment_error_counter() -> None:
        """Increment the error counter metric."""
        instruments = get_instruments()
        if instruments["query_errors"]:
            instruments["query_errors"].add(1)
