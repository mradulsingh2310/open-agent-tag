"""Code search sub-agent — limited tools for changelog generation."""

from __future__ import annotations

import logging
from typing import Any

from strike.common.cost import CostTracker
from strike.tools import TOOL_SCHEMAS
from strike.common.config import Settings

log = logging.getLogger("strike.agents.code_search")

# Code-search tools the sub-agent is allowed to use
_CODE_TOOL_NAMES = {"search_code", "read_file", "list_files"}

CODE_SEARCH_TOOL_SCHEMAS: list[dict[str, Any]] = [
    t for t in TOOL_SCHEMAS if t["name"] in _CODE_TOOL_NAMES
]


async def run_code_search_agent(
    *,
    prompt: str,
    repo_name: str,
    config: Settings,
    dispatcher: Any,
    parent_tracker: CostTracker | None = None,
) -> str:
    """Run a code-search sub-agent with limited tools.

    This agent is invoked by the changelog generator to explore the codebase.
    It has access to search_code, read_file, and list_files tools only.

    Args:
        prompt: The question to ask the code-search agent.
        repo_name: The repository name to focus on.
        config: Application settings.
        dispatcher: Tool dispatcher for code search tools.
        parent_tracker: Optional parent cost tracker to roll up costs.

    Returns:
        The agent's response about the codebase.
    """
    # Import here to avoid circular dependency
    from strike.agents.slack import run_slack_agent

    enhanced_prompt = (
        f"You are a code-search assistant helping generate release notes. "
        f"Focus on the '{repo_name}' repo. Answer concisely.\n\n"
        f"{prompt}"
    )

    child_tracker = CostTracker(f"code_search:{repo_name}") if parent_tracker else None

    result = await run_slack_agent(
        query=enhanced_prompt,
        config=config,
        dispatcher=dispatcher,
        tools=CODE_SEARCH_TOOL_SCHEMAS,
        system_prompt=(
            "You are a code-search assistant. You have access to search_code, "
            "read_file, and list_files tools. Answer questions about the codebase "
            "concisely and factually. Do not speculate."
        ),
        max_rounds=8,
        cost_tracker=child_tracker,
    )

    if child_tracker and parent_tracker:
        parent_tracker.add_child(child_tracker)

    return result
