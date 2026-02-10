"""Claude tool_use agent loop — no framework, full control."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import anthropic

from strike.system_prompt import build_system_prompt
from strike.telemetry import get_instruments
from strike.tools import TOOL_SCHEMAS, ToolDispatcher
from strike.utils.config import Settings

log = logging.getLogger("strike.agent")

async def run_agent(
    query: str,
    config: Settings,
    dispatcher: ToolDispatcher,
    thread_context: list[dict[str, str]] | None = None,
    on_tool_call: Callable[[list[tuple[str, dict]]], Awaitable[None]] | None = None,
) -> str:
    """Run the agent loop and return the final text response.

    Args:
        query: The user's question (with @strike mention stripped).
        config: Application settings.
        dispatcher: Tool dispatcher wired to all services.
        thread_context: Optional previous Q&A pairs from the Slack thread.
        on_tool_call: Optional async callback invoked with (name, input) pairs
            before each batch of tool calls is dispatched.

    Returns:
        The agent's final text answer (Slack mrkdwn formatted).
    """
    instruments = get_instruments()
    if instruments["query_count"]:
        instruments["query_count"].add(1)

    client = anthropic.AsyncAnthropic(api_key=config.anthropic_api_key)
    system = build_system_prompt(config)

    # Build messages — thread context first, then the new question
    messages: list[dict[str, Any]] = []
    if thread_context:
        for entry in thread_context:
            messages.append({"role": entry["role"], "content": entry["content"]})

    messages.append({"role": "user", "content": query})

    use_vision_model = False
    total_input_tokens = 0
    total_output_tokens = 0
    total_input_cost = 0.0
    total_output_cost = 0.0
    start_time = time.monotonic()

    def _record_usage(resp, model_id: str) -> None:
        nonlocal total_input_tokens, total_output_tokens
        nonlocal total_input_cost, total_output_cost
        inp_tok = resp.usage.input_tokens
        out_tok = resp.usage.output_tokens
        total_input_tokens += inp_tok
        total_output_tokens += out_tok

        pricing = config.model_pricing.get(model_id, {})
        total_input_cost += inp_tok * pricing.get("input", 0) / 1_000_000
        total_output_cost += out_tok * pricing.get("output", 0) / 1_000_000

    def _emit_metrics(round_count: int) -> None:
        if not instruments["agent_duration"]:
            return
        elapsed_ms = (time.monotonic() - start_time) * 1000
        instruments["agent_duration"].record(elapsed_ms)
        instruments["agent_rounds"].record(round_count)
        instruments["tokens_input"].add(total_input_tokens)
        instruments["tokens_output"].add(total_output_tokens)
        instruments["cost_input"].add(total_input_cost)
        instruments["cost_output"].add(total_output_cost)
        instruments["cost_total"].add(total_input_cost + total_output_cost)

    try:
        for round_num in range(1, config.max_tool_rounds + 1):
            model = config.claude_vision_model if use_vision_model else config.claude_model
            log.info("Agent round %d (model: %s)", round_num, model)
            use_vision_model = False  # reset after use

            response = await client.messages.create(
                model=model,
                max_tokens=4096,
                system=system,
                tools=TOOL_SCHEMAS,
                messages=messages,
            )
            _record_usage(response, model)

            # Check if Claude is done (final text answer)
            if response.stop_reason == "end_turn":
                _emit_metrics(round_num)
                return _extract_text(response)

            # Claude wants to use tools
            if response.stop_reason == "tool_use":
                # Append the full assistant response (text + tool_use blocks)
                messages.append({"role": "assistant", "content": response.content})

                # Execute all tool calls concurrently
                tool_blocks = [b for b in response.content if b.type == "tool_use"]
                for b in tool_blocks:
                    log.info("Tool call: %s(%s)", b.name, b.input)

                if on_tool_call:
                    await on_tool_call([(b.name, b.input) for b in tool_blocks])

                results = await asyncio.gather(
                    *(dispatcher.dispatch(b.name, b.input) for b in tool_blocks)
                )

                tool_results = [
                    {
                        "type": "tool_result",
                        "tool_use_id": b.id,
                        "content": result,
                    }
                    for b, result in zip(tool_blocks, results)
                ]

                messages.append({"role": "user", "content": tool_results})

                # If any tool returned image content, switch to vision model next round
                if any(b.name == "fetch_confluence_image" for b in tool_blocks):
                    use_vision_model = True

                continue

            # Unexpected stop reason — return whatever text we have
            log.warning("Unexpected stop_reason: %s", response.stop_reason)
            _emit_metrics(round_num)
            return _extract_text(response)

        # Hit max rounds — ask Claude to summarize findings so far (no tools)
        log.warning("Hit max tool rounds (%d)", config.max_tool_rounds)
        messages.append(
            {
                "role": "user",
                "content": (
                    "You have run out of tool rounds. Do NOT call any more tools. "
                    "Summarize everything you have found so far and provide a partial "
                    "answer based on what you've gathered. At the end, let the user "
                    "know you couldn't finish searching and suggest they ask a more "
                    "narrowly scoped follow-up question in this thread."
                ),
            }
        )
        wrap_up = await client.messages.create(
            model=config.claude_model,
            max_tokens=4096,
            system=system,
            messages=messages,
        )
        _record_usage(wrap_up, config.claude_model)
        _emit_metrics(config.max_tool_rounds)
        return _extract_text(wrap_up)

    except Exception:
        if instruments["query_errors"]:
            instruments["query_errors"].add(1)
        _emit_metrics(0)
        raise


def _extract_text(response) -> str:
    """Pull text blocks out of a Claude response."""
    parts = []
    for block in response.content:
        if hasattr(block, "text"):
            parts.append(block.text)
    return "\n".join(parts) if parts else ""
