"""Tool schemas and dispatcher for the agentic changelog generator."""

from __future__ import annotations

import logging
from typing import Any

from strike.cost_tracker import CostTracker
from strike.tools import TOOL_SCHEMAS, ToolDispatcher
from strike.utils.config import Settings

log = logging.getLogger("strike.changelog_tools")

# Code-search tools the sub-agent is allowed to use
_CODE_TOOL_NAMES = {"search_code", "read_file", "list_files"}

CODE_SEARCH_TOOL_SCHEMAS: list[dict[str, Any]] = [
    t for t in TOOL_SCHEMAS if t["name"] in _CODE_TOOL_NAMES
]

CHANGELOG_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "fetch_pr_diff",
        "description": (
            "Fetch the full diff for a merged PR. Use this when the triage "
            "flagged a PR as needing deeper analysis, or when the PR title/"
            "description is unclear about what changed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pr_number": {
                    "type": "integer",
                    "description": "The PR number to fetch the diff for",
                },
            },
            "required": ["pr_number"],
        },
    },
    {
        "name": "call_strike_agent",
        "description": (
            "Invoke a code-search sub-agent to explore the codebase. "
            "Use this when you need to understand how a feature works, "
            "find related code, or understand the impact of a change. "
            "The sub-agent can search code, read files, and list directories."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "What to ask the code-search agent",
                },
                "repo": {
                    "type": "string",
                    "description": "Optional: hint which repo to focus on",
                },
            },
            "required": ["prompt"],
        },
    },
]


class ChangelogToolDispatcher:
    """Routes changelog agent tool calls to the appropriate handler."""

    def __init__(
        self,
        *,
        github_client: Any,
        repo_name: str,
        config: Settings,
        agent_dispatcher: ToolDispatcher,
        parent_tracker: CostTracker | None = None,
    ) -> None:
        self._github = github_client
        self._repo_name = repo_name
        self._config = config
        self._agent_dispatcher = agent_dispatcher
        self._parent_tracker = parent_tracker

    async def dispatch(self, tool_name: str, tool_input: dict[str, Any]) -> str:
        handler = getattr(self, f"_handle_{tool_name}", None)
        if not handler:
            return f"Unknown tool: {tool_name}"
        try:
            return await handler(tool_input)
        except Exception as e:
            log.exception("Changelog tool %s failed", tool_name)
            return f"Error executing {tool_name}: {e}"

    async def _handle_fetch_pr_diff(self, inp: dict) -> str:
        return await self._github.get_pr_diff(
            repo=self._repo_name,
            pr_number=inp["pr_number"],
        )

    async def _handle_call_strike_agent(self, inp: dict) -> str:
        from strike.agent import run_agent

        repo_hint = inp.get("repo", self._repo_name)
        prompt = (
            f"You are a code-search assistant helping generate release notes. "
            f"Focus on the '{repo_hint}' repo. Answer concisely.\n\n"
            f"{inp['prompt']}"
        )

        child_tracker = CostTracker(f"code_search:{repo_hint}") if self._parent_tracker else None

        result = await run_agent(
            query=prompt,
            config=self._config,
            dispatcher=self._agent_dispatcher,
            tools=CODE_SEARCH_TOOL_SCHEMAS,
            system_prompt=(
                "You are a code-search assistant. You have access to search_code, "
                "read_file, and list_files tools. Answer questions about the codebase "
                "concisely and factually. Do not speculate."
            ),
            max_rounds=8,
            cost_tracker=child_tracker,
        )

        if child_tracker and self._parent_tracker:
            self._parent_tracker.add_child(child_tracker)

        return result
