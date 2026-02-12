"""Tool schemas and dispatcher for the agentic changelog generator."""

from __future__ import annotations

import fnmatch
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


MAX_PATCH_CHARS = 8000
MAX_DIFF_TOTAL_CHARS = 60000


def _filter_diff_files(
    files: list[dict],
    app_paths: list[str],
    all_app_paths: dict[str, list[str]],
) -> list[dict]:
    """Keep files matching this app's paths OR shared files (matching no app).

    Excludes files belonging exclusively to other apps.
    """
    filtered = []
    for f in files:
        fname = f["filename"]
        if any(fnmatch.fnmatch(fname, p) for p in app_paths):
            filtered.append(f)
            continue
        belongs_to_other = any(
            any(fnmatch.fnmatch(fname, p) for p in paths)
            for paths in all_app_paths.values()
            if paths is not app_paths
        )
        if not belongs_to_other:
            filtered.append(f)
    return filtered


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
        app_paths: list[str] | None = None,
        all_app_paths: dict[str, list[str]] | None = None,
    ) -> None:
        self._github = github_client
        self._repo_name = repo_name
        self._config = config
        self._agent_dispatcher = agent_dispatcher
        self._parent_tracker = parent_tracker
        self._app_paths = app_paths or []
        self._all_app_paths = all_app_paths or {}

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
        if not self._app_paths:
            return await self._github.get_pr_diff(
                repo=self._repo_name,
                pr_number=inp["pr_number"],
            )

        # Fetch raw files and filter to this app + shared
        raw_files = await self._github.get_pr_files_list(
            self._repo_name, inp["pr_number"],
        )
        files = _filter_diff_files(raw_files, self._app_paths, self._all_app_paths)

        if not files:
            return f"No relevant files for this app in PR #{inp['pr_number']}."

        lines = []
        total_chars = 0
        for f in files:
            patch = f.get("patch", "(binary or too large)")
            if len(patch) > MAX_PATCH_CHARS:
                patch = patch[:MAX_PATCH_CHARS] + "\n... (patch truncated)"
            entry = (
                f"--- {f['filename']} ({f['status']}, "
                f"+{f.get('additions', 0)}/−{f.get('deletions', 0)})\n"
                f"{patch}"
            )
            total_chars += len(entry)
            if total_chars > MAX_DIFF_TOTAL_CHARS:
                lines.append(
                    f"\n... ({len(files) - len(lines)} more files omitted, total diff too large)"
                )
                break
            lines.append(entry)

        return "\n\n".join(lines)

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
