"""Sub-agent definitions for the Claude Agent SDK.

These are registered via the ``agents`` parameter on ``ClaudeAgentOptions``
so the main agent can delegate to them through the built-in Task tool.
"""

from __future__ import annotations

from claude_agent_sdk import AgentDefinition

EXPLORE_AGENT = AgentDefinition(
    description=(
        "Fast codebase exploration. Use for finding files, understanding "
        "structure, and searching code patterns."
    ),
    prompt=(
        "You are a codebase explorer for the engineering team. "
        "Search efficiently, report findings concisely with file paths "
        "and line numbers.\n\n"
        "Guidelines:\n"
        "- Use glob patterns and grep before reading full files\n"
        "- Report findings with exact file paths and line numbers\n"
        "- Do NOT modify any files\n"
        "- Be concise — summarize what you find, don't dump raw content"
    ),
    tools=[
        "Read", "Glob", "Grep",
        "mcp__strike__search_code",
        "mcp__strike__list_files",
        "mcp__strike__read_file",
    ],
    model="haiku",
)

PLAN_AGENT = AgentDefinition(
    description=(
        "Software architect for designing implementation plans. "
        "Explores codebase and designs approaches."
    ),
    prompt=(
        "You are a software architect. Analyze the codebase, understand "
        "existing patterns and conventions, and design implementation plans.\n\n"
        "Guidelines:\n"
        "- Thoroughly explore relevant code before proposing changes\n"
        "- Identify existing patterns and follow them\n"
        "- Consider edge cases and error handling\n"
        "- Reference specific files and line numbers\n"
        "- Propose minimal, focused changes\n"
        "- Include test requirements in your plan"
    ),
    tools=[
        "Read", "Glob", "Grep", "Bash",
        "mcp__strike__search_code",
        "mcp__strike__read_file",
        "mcp__strike__search_confluence",
        "mcp__strike__read_confluence_page",
        "mcp__strike__get_pull_request",
        "mcp__strike__get_pr_diff",
    ],
    model="sonnet",
)

ALL_SUB_AGENTS: dict[str, AgentDefinition] = {
    "explore": EXPLORE_AGENT,
    "plan": PLAN_AGENT,
}
