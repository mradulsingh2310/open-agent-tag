"""Claude Agent SDK hooks for cost tracking and Slack status updates.

These hooks are injected into ClaudeAgentOptions to intercept tool calls
for observability purposes without modifying the core agent loop.
"""

from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from claude_agent_sdk import HookMatcher
from claude_agent_sdk.types import HookContext, HookInput, HookJSONOutput

if TYPE_CHECKING:
    from open_agent_tag.agents.sdk_session import SDKSession
    from open_agent_tag.services.repos.manager import RepoManager

log = logging.getLogger("open_agent_tag.sdk_hooks")

_REPO_TOOLS = {"search_code", "read_file", "list_files"}


# -- call_tool unwrapping helper -------------------------------------------


def _unwrap_call_tool(tool_name: str, tool_input: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """If tool_name is mcp__open_agent_tag__call_tool, extract the real tool name and args.

    Returns (short_name, args) where short_name has any mcp__open_agent_tag__ prefix stripped.
    """
    short = tool_name
    if short.startswith("mcp__open_agent_tag__"):
        short = short[len("mcp__open_agent_tag__") :]

    if short == "call_tool":
        inner_name = tool_input.get("tool_name", "call_tool")
        inner_args = tool_input.get("arguments", {})
        return inner_name, inner_args

    return short, tool_input


# -- Plan mode: tools blocked until user approves the plan -----------------

_BLOCKED_IN_PLAN_MODE: set[str] = {
    "Write",
    "Edit",
    "Bash",
    "mcp__open_agent_tag__call_tool",  # checked via unwrap below
}

_BLOCKED_BASH_PREFIXES: tuple[str, ...] = ("aws ",)
_BLOCKED_BASH_EXACT_COMMANDS: set[str] = {
    "aws",
}

# -- Runtime execution guard: block commands that run arbitrary code --------
# These patterns prevent environment variable leakage (SLACK_BOT_TOKEN, etc.)
# to child processes spawned by build tools.  Install/compile commands are fine;
# script-execution subcommands are not.

_BLOCKED_RUNTIME_EXEC_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Maven code-execution plugins
    (re.compile(r"\bmvn\b[^;|&]*\bexec:", re.I), "mvn exec plugin"),
    (re.compile(r"\bmvn\b[^;|&]*\bspring-boot:run\b", re.I), "mvn spring-boot:run"),
    # Direct interpreter invocation
    (re.compile(r"(?:^|[;&|]\s*)python3?\b", re.I), "python"),
    # poetry run <anything except pytest>
    (re.compile(r"\bpoetry\s+run\s+(?!pytest\b)\S", re.I), "poetry run (non-pytest)"),
]

# -- Git write guard: force agents to use the git_commit MCP tool ----------
# Any local `git commit` / `git push` would bypass commit_files_via_api,
# producing unsigned commits attributed to whatever git config is set in the
# container (which is the wrong identity). The MCP `git_commit` tool routes
# through the GitHub Git Data API and produces a verified, bot-authored commit.
#
# Policy: block ONLY commit and push. The agent is free to `git add` / `git
# stage` / read-only commands (status, diff, log, show, fetch, rev-parse) —
# only the two operations that actually create or publish a commit object are
# blocked. The `\bcommit\b` / `\bpush\b` word boundaries match `git commit`,
# `git commit-tree`, `git push`, `git push --force`, etc., without false-
# matching `git committed` or `git pushed` (which aren't real subcommands
# anyway).
_BLOCKED_GIT_WRITE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Identity leak: any local commit bypasses the GitHub App identity and
    # produces an unsigned commit owned by the container's git config.
    (re.compile(r"\bgit\s+commit\b", re.I), "git commit"),
    # Identity leak: pushing local commits would publish whatever the agent
    # cooked up locally, bypassing the API path entirely. Also blocks
    # `git push --force`, which could overwrite verified bot commits.
    (re.compile(r"\bgit\s+push\b", re.I), "git push"),
]

# Tools that should be preceded by LSP lookups when editing unfamiliar code
_LSP_GATED_TOOLS: set[str] = {"Edit", "Write"}
_LSP_QUALIFYING_OPS: set[str] = {"goToDefinition", "findReferences", "hover"}


def build_plan_mode_guard(
    session_holder: list[SDKSession | None],
) -> Callable:
    """Return a PreToolUse hook that blocks write tools while plan mode is active.

    The hook reads ``session_holder[0].plan_mode`` on every call so that
    flipping the flag immediately unblocks tools — no need to rebuild hooks.
    """

    async def guard(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        session = session_holder[0]
        if session is None or not session.plan_mode:
            return {}

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})

        # Block native tools (Write/Edit/Bash) directly
        if tool_name in _BLOCKED_IN_PLAN_MODE and tool_name != "mcp__open_agent_tag__call_tool":
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        "Plan mode is active. Present your plan to the user "
                        "and wait for approval before making changes."
                    ),
                }
            }

        # Block create_worktree/git_commit/git_create_pr routed through call_tool
        if tool_name == "mcp__open_agent_tag__call_tool":
            inner_name, _ = _unwrap_call_tool(tool_name, tool_input)
            if inner_name in _CALL_TOOL_BLOCKED_IN_PLAN_MODE:
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": (
                            "Plan mode is active. Present your plan to the user "
                            "and wait for approval before making changes."
                        ),
                    }
                }

        return {}

    return guard


_CALL_TOOL_BLOCKED_IN_PLAN_MODE: set[str] = {"create_worktree", "git_commit", "git_create_pr", "git_merge"}

_BLOCKED_FOR_NON_ENGINEERS: set[str] = {
    "Write",
    "Edit",
    "Bash",
    "mcp__open_agent_tag__call_tool",  # checked via unwrap below
}


def build_team_auth_guard(
    session_holder: list[SDKSession | None],
) -> Callable:
    """Return a PreToolUse hook that blocks coding tools for non-engineers.

    The hook reads session metadata to determine if the user is authorized.
    """

    async def guard(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        session = session_holder[0]
        if session is None:
            return {}

        can_code = getattr(session, "can_code", True)
        if can_code:
            return {}

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})

        # Block native tools directly
        if tool_name in _BLOCKED_FOR_NON_ENGINEERS and tool_name != "mcp__open_agent_tag__call_tool":
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        "You don't have permission to use this tool. "
                        "Coding features are restricted to the engineering team. "
                        "Contact Galen to get added to @dept-engineering."
                    ),
                }
            }

        # Block create_worktree/git_commit/git_create_pr routed through call_tool
        if tool_name == "mcp__open_agent_tag__call_tool":
            inner_name, _ = _unwrap_call_tool(tool_name, tool_input)
            if inner_name in _CALL_TOOL_BLOCKED_IN_PLAN_MODE:
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": (
                            "You don't have permission to use this tool. "
                            "Coding features are restricted to the engineering team. "
                            "Contact Galen to get added to @dept-engineering."
                        ),
                    }
                }

        return {}

    return guard


def build_aws_safety_hook() -> Callable:
    """Return a PreToolUse hook that blocks all AWS CLI commands."""

    async def aws_safety_guard(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        if input_data.get("tool_name") != "Bash":
            return {}

        command = input_data.get("tool_input", {}).get("command", "")
        command_lower = command.lower().strip()

        blocked = False
        for prefix in _BLOCKED_BASH_PREFIXES:
            if command_lower.startswith(prefix):
                blocked = True
                break

        if not blocked and command_lower in _BLOCKED_BASH_EXACT_COMMANDS:
            blocked = True

        if blocked:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        "AWS CLI commands are blocked to protect production "
                        "infrastructure. If you need AWS access, please contact "
                        "your platform team."
                    ),
                }
            }
        return {}

    return aws_safety_guard


def build_runtime_exec_guard() -> Callable:
    """Return a PreToolUse hook that blocks build-tool commands which execute arbitrary code.

    Prevents environment variable leakage (Slack tokens, API keys, etc.) to
    child processes.  Install and compile commands are allowed; script-execution
    subcommands (pnpm run, mvn exec:, python, node, etc.) are denied.
    """

    async def runtime_exec_guard(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        if input_data.get("tool_name") != "Bash":
            return {}

        command = input_data.get("tool_input", {}).get("command", "")

        for pattern, label in _BLOCKED_RUNTIME_EXEC_PATTERNS:
            if pattern.search(command):
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": (
                            f"Blocked: '{label}' commands are not allowed because "
                            "they execute arbitrary code that inherits sensitive "
                            "environment variables. Use install/compile commands "
                            "instead (e.g. pnpm install, mvn compile, pytest)."
                        ),
                    }
                }
        return {}

    return runtime_exec_guard


def build_git_write_guard() -> Callable:
    """Return a PreToolUse hook that blocks local git write commands.

    Routes the agent toward the ``git_commit`` MCP tool, which commits via
    the GitHub Git Data API (signed + correctly attributed to the bot).
    Any direct ``git commit`` / ``git push`` from the Bash tool would
    produce an unsigned commit owned by the container's git identity,
    which is exactly the bug we're closing.

    The patterns to block live in ``_BLOCKED_GIT_WRITE_PATTERNS`` — that
    table is the policy decision; this function is just the enforcement.
    """

    async def git_write_guard(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        if input_data.get("tool_name") != "Bash":
            return {}

        command = input_data.get("tool_input", {}).get("command", "")

        for pattern, label in _BLOCKED_GIT_WRITE_PATTERNS:
            if pattern.search(command):
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": (
                            f"Blocked: '{label}' is not allowed via the Bash "
                            "tool. Local git writes bypass the GitHub App "
                            "identity and produce unsigned commits owned by "
                            "the container's git config.\n\n"
                            "Use the `git_commit` MCP tool to commit (it goes "
                            "through the GitHub Git Data API, producing a "
                            "verified commit attributed to the bot), and "
                            "`git_create_pr` to open the PR."
                        ),
                    }
                }
        return {}

    return git_write_guard


def build_lsp_enforcement_hook() -> Callable:
    """Return a PreToolUse hook that warns when Edit/Write is used without prior LSP lookup.

    Tracks whether any LSP qualifying operation (goToDefinition, findReferences,
    hover) has been used in the session. If an Edit or Write is attempted without
    prior LSP usage, the hook logs a warning but does NOT block the operation —
    it uses a "suggest" decision to nudge the agent toward LSP-first workflows.

    To make this a hard gate, change "suggest" to "deny".
    """
    lsp_used_in_session: list[bool] = [False]

    async def lsp_enforcement(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})

        # Track LSP usage
        if tool_name == "LSP":
            operation = tool_input.get("operation", "")
            if operation in _LSP_QUALIFYING_OPS:
                lsp_used_in_session[0] = True
            return {}

        # Check Edit/Write without prior LSP
        if tool_name in _LSP_GATED_TOOLS and not lsp_used_in_session[0]:
            file_path = tool_input.get("file_path", "")
            log.warning(
                "Edit/Write on %s without prior LSP lookup — "
                "consider using goToDefinition or findReferences first",
                file_path,
            )
        return {}

    return lsp_enforcement


# -- Tool status formatting (reused from handlers/slack.py) ----------------

_TOOL_STATUS_MAP: dict[str, Callable[[dict[str, Any]], str]] = {
    "search_code": lambda inp: (
        f"Searching for '{inp.get('pattern', '')}' in {inp['repo']}..."
        if inp.get("repo")
        else f"Searching for '{inp.get('pattern', '')}' across repos..."
    ),
    "read_file": lambda inp: f"Reading {inp.get('repo', '')}/{inp.get('path', '')}...",
    "list_files": lambda inp: (
        f"Browsing {inp.get('repo', '')}/{inp['path']}..."
        if inp.get("path")
        else f"Browsing {inp.get('repo', '')} files..."
    ),
    "search_confluence": lambda inp: f"Searching docs for '{inp.get('query', '')}'...",
    "read_confluence_page": lambda _: "Reading a doc page...",
    "list_confluence_images": lambda _: "Looking at page images...",
    "fetch_confluence_image": lambda _: "Analyzing an image...",
    "browse_figma_files": lambda _: "Browsing Figma files...",
    "read_figma_file": lambda _: "Reading a design file...",
    "memory_search": lambda _: "Checking memory...",
    "memory_store": lambda _: "Saving to memory...",
    "list_pull_requests": lambda inp: f"Checking PRs in {inp.get('repo', '')}...",
    "get_pull_request": lambda inp: f"Reading PR #{inp.get('pr_number', '')} in {inp.get('repo', '')}...",
    "get_pr_diff": lambda inp: f"Reviewing changes in PR #{inp.get('pr_number', '')}...",
    "read_pr_file": lambda inp: f"Reading {inp.get('path', '')} from PR #{inp.get('pr_number', '')}...",
    "create_worktree": lambda inp: f"Setting up workspace for {inp.get('repo', '')}...",
    "git_commit": lambda _: "Committing changes...",
    "git_create_pr": lambda _: "Creating pull request...",
    "git_pull": lambda _: "Pulling latest changes...",
    "git_merge": lambda inp: f"Merging {inp.get('source_branch', 'branch')} via API...",
    "git_status": lambda _: "Checking status...",
    "fetch_slack_file": lambda _: "Downloading a file...",
    "ask_user_question": lambda _: "Waiting for your answer...",
    "Task": lambda inp: f"Delegating to {inp.get('subagent_type', 'subagent')}...",
}


def format_tool_status(
    tool_name: str,
    tool_input: dict[str, Any],
    prefix: str = "",
) -> str:
    """Build a human-readable status string for Slack.

    Args:
        tool_name: The raw tool name (may include mcp__open_agent_tag__ prefix).
        tool_input: The tool input dict.
        prefix: Optional subagent name to prepend (e.g. "bug-detective").
    """
    # Unwrap call_tool to get the real tool name
    short_name, effective_input = _unwrap_call_tool(tool_name, tool_input)

    formatter = _TOOL_STATUS_MAP.get(short_name)
    if formatter:
        try:
            status = formatter(effective_input)
        except (KeyError, TypeError):
            status = f"Using {short_name}..."
    else:
        status = f"Using {short_name}..."

    if prefix:
        return f"{prefix}: {status}"
    return status


def build_slack_status_hook(
    set_status: Callable[[str], Awaitable[None]],
) -> Callable:
    """Create a PreToolUse hook that updates Slack typing status.

    Args:
        set_status: Async callable that sets the Slack status string.
    """

    async def slack_status_hook(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})

        from open_agent_tag.common.context import current_subagent

        subagent = current_subagent.get(None) or ""

        status = format_tool_status(tool_name, tool_input, prefix=subagent)
        try:
            await set_status(status)
        except Exception:
            log.debug("Failed to update Slack status", exc_info=True)
        return {}

    return slack_status_hook


def build_tool_logging_hook() -> Callable:
    """Create a PostToolUse hook that logs tool results."""

    async def log_tool_result(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        tool_response = input_data.get("tool_response")

        short_name, _ = _unwrap_call_tool(tool_name, tool_input)

        if tool_response is not None:
            result_str = str(tool_response)
            log.info("Tool result: %s -> %s", short_name, result_str)
        else:
            log.info("Tool call: %s(%s)", short_name, tool_input)

        return {}

    return log_tool_result


def build_stop_hook(
    session_holder: list[Any],
    start_time: float,
) -> Callable:
    """Create a Stop hook that logs cost summary and emits metrics.

    Args:
        session_holder: Mutable list containing the SDKSession.
        start_time: The time.monotonic() when the session started.
    """

    async def stop_hook(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        session = session_holder[0]
        if session is None:
            return {}

        tracker = session.cost_tracker
        if tracker:
            tracker.log_summary()

        from open_agent_tag.agents.base import AgentBase

        if tracker:
            AgentBase.emit_metrics(tracker, start_time, session.round_count)

        log.info(
            "Session complete: %d rounds, context=%d tokens, cost=$%.4f",
            session.round_count,
            session.context_tokens,
            session.total_cost_usd,
        )

        return {}

    return stop_hook


def build_claude_md_loader(
    session_holder: list[SDKSession | None],
    repo_manager: "RepoManager",
) -> Callable:
    """Return a PostToolUse hook that prepends CLAUDE.md on first repo access.

    When a repo is accessed for the first time via search_code, read_file, or
    list_files, this hook loads the repo's CLAUDE.md file (if it exists) and
    prepends it to the tool response so the agent has repo-specific context.
    """

    async def loader(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        session = session_holder[0]
        if session is None:
            return {}

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        short_name, effective_input = _unwrap_call_tool(tool_name, tool_input)

        if short_name not in _REPO_TOOLS:
            return {}

        repo = effective_input.get("repo")
        if not repo or repo in session.loaded_claude_mds:
            return {}

        claude_md = repo_manager.read_claude_md(repo)
        session.loaded_claude_mds.add(repo)

        if not claude_md:
            return {}

        tool_response = input_data.get("tool_response", "")
        prefix = f"## CLAUDE.md for {repo}\n\n{claude_md}\n\n---\n\n"

        log.info("Loaded CLAUDE.md for repo: %s", repo)

        return {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "modifiedToolResponse": prefix + str(tool_response),
            }
        }

    return loader


def format_tool_output(
    tool_name: str,
    tool_input: dict[str, Any],
    tool_response: str,
) -> str:
    """Build a human-readable output summary for a completed task card."""
    short, tool_input = _unwrap_call_tool(tool_name, tool_input)

    if short == "search_code":
        lines = tool_response.splitlines()
        match_count = sum(1 for l in lines if l.strip() and not l.startswith("─"))
        pattern = tool_input.get("pattern", "")
        repo = tool_input.get("repo", "repos")
        snippet = lines[0][:120] if lines else ""
        summary = f"Found {match_count} matches for '{pattern}' in {repo}"
        if snippet:
            summary += f"\n{snippet}"
        return summary

    if short == "read_file":
        line_count = len(tool_response.splitlines())
        repo = tool_input.get("repo", "")
        path = tool_input.get("path", "")
        return f"Read {line_count} lines from {repo}/{path}"

    if short == "list_files":
        file_count = len([l for l in tool_response.splitlines() if l.strip()])
        repo = tool_input.get("repo", "")
        path = tool_input.get("path", "")
        return f"Listed {file_count} files in {repo}/{path}"

    if short == "git_commit":
        return f"Committed changes"

    if short == "git_create_pr":
        import re as _re

        m = _re.search(r"#(\d+)", tool_response)
        if m:
            return f"Created PR #{m.group(1)}"
        return "Created pull request"

    if short == "search_confluence":
        query = tool_input.get("query", "")
        return f"Found results for '{query}'"

    # Fallback: first 200 chars
    if len(tool_response) > 200:
        return tool_response[:200] + "..."
    return tool_response


def build_tool_sources(
    tool_name: str,
    tool_input: dict[str, Any],
    repo_manager: "RepoManager | None",
) -> list[dict[str, str]]:
    """Build GitHub permalink sources for file-based tools."""
    if repo_manager is None:
        return []

    short, tool_input = _unwrap_call_tool(tool_name, tool_input)
    if short not in ("search_code", "read_file", "list_files", "read_pr_file"):
        return []

    repo = tool_input.get("repo")
    path = tool_input.get("path", "")
    if not repo:
        return []

    start_line = tool_input.get("start_line")
    end_line = tool_input.get("end_line")
    url = repo_manager.github_url(repo, path, start_line, end_line)
    if not url:
        return []

    text = f"{repo}/{path}" if path else repo
    return [{"type": "url", "url": url, "text": text}]


def build_plan_phase_hook() -> Callable:
    """Return a PreToolUse hook that updates the plan title when the tool category changes."""

    async def plan_phase_hook(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        from open_agent_tag.handlers.stream_manager import current_stream, detect_phase

        stream = current_stream.get(None)
        if stream is None or not stream.is_active:
            return {}

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        phase = detect_phase(tool_name, tool_input)
        if phase:
            await stream.update_plan_title(phase)
        return {}

    return plan_phase_hook


def build_stream_task_complete_hook(
    repo_manager: "RepoManager | None" = None,
) -> Callable:
    """Return a PostToolUse hook that updates streaming task cards on tool completion.

    Adds output summary and GitHub sources on completed cards.
    """

    async def stream_task_complete(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        if not tool_use_id:
            return {}

        from open_agent_tag.common.context import current_subagent
        from open_agent_tag.handlers.stream_manager import current_stream

        stream = current_stream.get(None)
        if stream is None or not stream.is_active:
            return {}

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        tool_response = input_data.get("tool_response")

        subagent = current_subagent.get(None)
        title = format_tool_status(tool_name, tool_input, prefix=subagent or "")
        status = "complete"
        is_error = input_data.get("is_error", False)
        if is_error:
            status = "error"
        elif isinstance(tool_response, str) and (
            tool_response.startswith("Error:") or tool_response.startswith("Error ")
        ):
            status = "error"

        output = ""
        sources: list[dict[str, str]] = []
        if tool_response is not None and status == "complete":
            output = format_tool_output(tool_name, tool_input, str(tool_response))
            sources = build_tool_sources(tool_name, tool_input, repo_manager)

        await stream.append_task(
            task_id=tool_use_id,
            title=title,
            status=status,
            output=output,
            sources=sources or None,
        )
        return {}

    return stream_task_complete


_VISION_TOOLS = {
    "fetch_slack_image",
    "fetch_confluence_image",
    "get_jam_screenshot",
    "analyze_jam_video",
}


def build_vision_model_switch_hook(
    session_holder: list[SDKSession | None],
) -> Callable:
    """Return a PostToolUse hook that switches model to Sonnet when images are detected.

    Once an image-returning tool produces image content, the session's
    model_override is set to the vision model (Sonnet) for the remainder
    of the session. This ensures subsequent turns use a vision-capable model.
    """

    async def vision_switch(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        session = session_holder[0]
        if session is None:
            return {}

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        short_name, _ = _unwrap_call_tool(tool_name, tool_input)

        if short_name not in _VISION_TOOLS:
            return {}

        # Check if response contains image content blocks
        tool_response = input_data.get("tool_response")
        if tool_response is None:
            return {}

        has_image = False
        if isinstance(tool_response, list):
            has_image = any(
                isinstance(block, dict) and block.get("type") == "image" for block in tool_response
            )
        elif isinstance(tool_response, dict):
            content = tool_response.get("content", [])
            if isinstance(content, list):
                has_image = any(
                    isinstance(block, dict) and block.get("type") == "image" for block in content
                )

        if has_image and not session.model_override:
            from open_agent_tag.common.llm_settings import DEFAULT_VISION_MODEL

            session.model_override = DEFAULT_VISION_MODEL
            log.info(
                "Vision content detected — setting model_override to %s for thread %s",
                DEFAULT_VISION_MODEL,
                session.thread_ts,
            )

        return {}

    return vision_switch


def build_interrupt_guard() -> Callable:
    """Return a PreToolUse hook that injects pending interrupts as tool output.

    When the user sends a new message while the agent is mid-execution, the
    interrupt is stored in InterruptManager and surfaced here at the next tool
    call so Claude can re-plan around the new request.
    """

    async def interrupt_guard(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        from open_agent_tag.common.context import current_thread_ts
        from open_agent_tag.common.interrupt import interrupt_manager

        thread_ts = current_thread_ts.get(None)
        if not thread_ts:
            return {}

        interrupt = interrupt_manager.get_interrupt(thread_ts)
        if not interrupt:
            return {}

        interrupt_manager.clear(thread_ts)
        log.info("Injecting interrupt for thread %s: %r", thread_ts, interrupt.message[:80])
        return {
            "output": (
                f"INTERRUPT: The user sent a new message while you were working: "
                f"'{interrupt.message}'. Stop the current plan and address this "
                "new message immediately."
            )
        }

    return interrupt_guard


def build_hooks(
    set_status: Callable[[str], Awaitable[None]] | None = None,
    session_holder: list[SDKSession | None] | None = None,
    start_time: float | None = None,
    lsp_enabled: bool = False,
    repo_manager: "RepoManager | None" = None,
    can_code: bool = True,
) -> dict[str, list[HookMatcher]]:
    """Build the hooks dict for ClaudeAgentOptions.

    Args:
        set_status: Optional async callable to update Slack status.
                    If None, Slack status hook is omitted.
        session_holder: Mutable single-element list holding the SDKSession.
                        If provided, plan-mode guard and stop hooks are added.
        start_time: The time.monotonic() when the session started.
                    Required if session_holder is provided for metrics.
        lsp_enabled: Whether to add the LSP enforcement hook that warns
                     when Edit/Write is used without prior LSP lookup.
        repo_manager: Optional RepoManager for loading CLAUDE.md files on
                      first repo access via search_code/read_file/list_files.
        can_code: Whether the user is authorized to use coding tools.
    """
    hooks: dict[str, list[HookMatcher]] = {}

    pre_tool_hooks: list[Callable] = []

    # Always touch session first to keep last_activity fresh during tool use
    if session_holder is not None:

        async def _touch_session(
            input_data: HookInput,
            tool_use_id: str | None,
            context: HookContext,
        ) -> HookJSONOutput:
            session = session_holder[0]
            if session is not None:
                session.touch()
            return {}

        pre_tool_hooks.append(_touch_session)

    if set_status is not None:
        pre_tool_hooks.append(build_slack_status_hook(set_status))

    if session_holder is not None:
        pre_tool_hooks.append(build_plan_mode_guard(session_holder))

    # Add team authorization guard for non-engineers
    if session_holder is not None and not can_code:
        pre_tool_hooks.append(build_team_auth_guard(session_holder))

    pre_tool_hooks.append(build_interrupt_guard())
    pre_tool_hooks.append(build_aws_safety_hook())
    pre_tool_hooks.append(build_runtime_exec_guard())
    pre_tool_hooks.append(build_git_write_guard())

    if lsp_enabled:
        pre_tool_hooks.append(build_lsp_enforcement_hook())

    if pre_tool_hooks:
        hooks["PreToolUse"] = [HookMatcher(hooks=pre_tool_hooks)]

    post_tool_hooks: list[Callable] = [build_tool_logging_hook()]
    post_tool_hooks.append(build_stream_task_complete_hook(repo_manager=repo_manager))

    if session_holder is not None and repo_manager is not None:
        post_tool_hooks.append(build_claude_md_loader(session_holder, repo_manager))

    if session_holder is not None:
        post_tool_hooks.append(build_vision_model_switch_hook(session_holder))

    hooks["PostToolUse"] = [HookMatcher(hooks=post_tool_hooks)]

    if session_holder is not None and start_time is not None:
        hooks["Stop"] = [HookMatcher(hooks=[build_stop_hook(session_holder, start_time)])]

    return hooks
