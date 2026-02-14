"""Slack agent — handles Slack queries with tool use loop."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from strike.agents.base import AgentBase
from strike.common.cost import CostTracker
from strike.common.models import AgentCheckpoint, QueuedMessage
from strike.common.session import AgentSessionManager
from strike.prompts.builder import build_system_prompt
from strike.tools import TOOL_SCHEMAS, ToolDispatcher
from strike.common.config import Settings

if TYPE_CHECKING:
    pass

log = logging.getLogger("strike.agents.slack")


def _format_queued_messages(messages: list[QueuedMessage]) -> str:
    if len(messages) == 1:
        return f"[NEW MESSAGE from user: {messages[0].text}]"

    lines = [f"[{len(messages)} NEW MESSAGES from user:]"]
    for i, msg in enumerate(messages, 1):
        lines.append(f"  {i}. {msg.text}")
    return "\n".join(lines)


async def run_slack_agent(
    query: str,
    config: Settings,
    dispatcher: ToolDispatcher,
    thread_context: list[dict[str, str]] | None = None,
    on_tool_call: Callable[[list[tuple[str, dict]]], Awaitable[None]] | None = None,
    tools: list[dict[str, Any]] | None = None,
    system_prompt: str | None = None,
    max_rounds: int | None = None,
    cost_tracker: CostTracker | None = None,
    session_manager: AgentSessionManager | None = None,
    thread_ts: str | None = None,
    client: Any = None,
    channel: str | None = None,
    initial_messages: list[dict[str, Any]] | None = None,
    start_round: int = 1,
) -> str:
    AgentBase.increment_query_counter()

    tracker = cost_tracker or CostTracker("agent")
    tracker.set_phase("agent")
    tracked_client = AgentBase.create_tracked_client(config, tracker)
    system = system_prompt or build_system_prompt(config)
    effective_tools = tools if tools is not None else TOOL_SCHEMAS
    effective_max_rounds = max_rounds or config.max_tool_rounds

    if initial_messages:
        messages = initial_messages
    else:
        messages = AgentBase.build_messages(query, thread_context)

    use_vision_model = False
    start_time = time.monotonic()

    try:
        for round_num in range(start_round, effective_max_rounds + 1):
            model = (
                config.claude_vision_model if use_vision_model else config.claude_model
            )
            log.info("Agent round %d (model: %s)", round_num, model)
            use_vision_model = False

            response = await tracked_client.messages.create(
                model=model,
                max_tokens=4096,
                system=system,
                tools=effective_tools,
                messages=messages,
            )

            if response.stop_reason == "end_turn":
                AgentBase.emit_metrics(tracker, start_time, round_num)
                tracker.log_summary()
                return AgentBase.extract_text(response)

            if response.stop_reason == "tool_use":
                messages.append({"role": "assistant", "content": response.content})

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

                if session_manager and thread_ts:
                    queued = await session_manager.dequeue_all(thread_ts)
                    if queued:
                        if client and channel:
                            for msg in queued:
                                try:
                                    await client.reactions_remove(
                                        channel=channel,
                                        timestamp=msg.ts,
                                        name="hourglass_flowing_sand",
                                    )
                                except Exception:
                                    log.debug(
                                        "Failed to remove reaction from queued message"
                                    )

                        queued_content = _format_queued_messages(queued)
                        tool_results.append(
                            {
                                "type": "text",
                                "text": queued_content,
                            }
                        )

                messages.append({"role": "user", "content": tool_results})

                if session_manager and thread_ts:
                    checkpoint = AgentCheckpoint(
                        messages=list(messages),
                        round_num=round_num + 1,
                        original_query=query,
                        thread_context=thread_context,
                    )
                    await session_manager.save_checkpoint(thread_ts, checkpoint)

                if any(b.name == "fetch_confluence_image" for b in tool_blocks):
                    use_vision_model = True

                continue

            log.warning("Unexpected stop_reason: %s", response.stop_reason)
            AgentBase.emit_metrics(tracker, start_time, round_num)
            tracker.log_summary()
            return AgentBase.extract_text(response)

        log.warning("Hit max tool rounds (%d)", effective_max_rounds)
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
        wrap_up = await tracked_client.messages.create(
            model=config.claude_model,
            max_tokens=4096,
            system=system,
            messages=messages,
        )
        AgentBase.emit_metrics(tracker, start_time, effective_max_rounds)
        tracker.log_summary()
        return AgentBase.extract_text(wrap_up)

    except Exception:
        AgentBase.increment_error_counter()
        AgentBase.emit_metrics(tracker, start_time, 0)
        raise
