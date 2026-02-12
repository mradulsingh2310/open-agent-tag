"""Release notes agent — AI-powered changelog generation."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import anthropic

from strike.agents.base import AgentBase
from strike.common.cost import CostTracker, TrackedAnthropic
from strike.common.config import ChangelogAppConfig, ChangelogConfig, Settings

log = logging.getLogger("strike.agents.release_notes")


async def run_release_notes_agent(
    *,
    repo_name: str,
    display_name: str,
    tag: str,
    prs: list[dict],
    triage_results: list[dict[str, Any]],
    app_config: ChangelogAppConfig | ChangelogConfig,
    config: Settings,
    client: TrackedAnthropic,
    tracker: CostTracker,
    changelog_dispatcher: Any | None,
    system_prompt: str,
    user_message: str,
) -> str:
    """Run the release notes agent loop with changelog tools.

    This agent generates structured release notes by:
    1. Taking triage results from Haiku
    2. Optionally using tools to fetch PR diffs or search code
    3. Generating structured HTML release notes

    Args:
        repo_name: Repository name (e.g., "Zeus").
        display_name: Display name for the release (may differ in monorepos).
        tag: The version tag being released.
        prs: List of PR dicts with metadata.
        triage_results: Triage classifications from Haiku.
        app_config: Changelog configuration (app or repo level).
        config: Application settings.
        client: TrackedAnthropic client for API calls.
        tracker: Cost tracker for recording usage.
        changelog_dispatcher: Optional tool dispatcher for changelog tools.
        system_prompt: The system prompt for the agent.
        user_message: The initial user message with PR context.

    Returns:
        HTML-formatted release notes.
    """
    tracker.set_phase("generation")

    messages: list[dict[str, Any]] = [{"role": "user", "content": user_message}]
    tools = []
    if changelog_dispatcher:
        # Import here to avoid circular dependency
        from strike.services.changelog_tools import CHANGELOG_TOOL_SCHEMAS
        tools = CHANGELOG_TOOL_SCHEMAS

    max_rounds = config.changelog_max_tool_rounds

    for round_num in range(1, max_rounds + 1):
        log.info("Changelog agent round %d/%d", round_num, max_rounds)

        response = await client.messages.create(
            model=config.changelog_model,
            max_tokens=8192,
            system=system_prompt,
            tools=tools if tools else anthropic.NOT_GIVEN,
            messages=messages,
        )

        if response.stop_reason == "end_turn":
            return AgentBase.extract_text(response)

        if response.stop_reason == "tool_use" and changelog_dispatcher:
            messages.append({"role": "assistant", "content": response.content})

            tool_blocks = [b for b in response.content if b.type == "tool_use"]
            for b in tool_blocks:
                log.info("Changelog tool call: %s(%s)", b.name, b.input)

            results = await asyncio.gather(
                *(changelog_dispatcher.dispatch(b.name, b.input) for b in tool_blocks)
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
            continue

        # Unexpected stop or no dispatcher
        return AgentBase.extract_text(response)

    # Hit max rounds — force a final answer without tools
    log.warning("Changelog agent hit max rounds (%d) — wrapping up", max_rounds)
    messages.append({
        "role": "user",
        "content": (
            "You have used all your tool rounds. Write the COMPLETE release notes "
            "now based on everything you have gathered so far. Do NOT call any tools. "
            "Start directly with <h1>Summary</h1> — no preamble."
        ),
    })
    wrap_up = await client.messages.create(
        model=config.changelog_model,
        max_tokens=8192,
        system=system_prompt,
        messages=messages,
    )
    return AgentBase.extract_text(wrap_up)
