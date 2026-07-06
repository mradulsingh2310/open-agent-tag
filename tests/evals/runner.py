"""Run a review agent against a scenario using its actual production config.

Uses claude_agent_sdk.query() — routes through Claude Code CLI (Max plan).
The agent runs with its real tools, model, and prompt — no overrides.
"""

from __future__ import annotations

from claude_agent_sdk import ClaudeAgentOptions, query
from claude_agent_sdk.types import (
    AssistantMessage,
    ResultMessage,
    TextBlock,
    ThinkingBlock,
    ToolUseBlock,
)

from open_agent_tag.agents.review_definitions import (
    CODE_QUALITY_REVIEWER,
    CONTEXT_REVIEWER,
    SECURITY_REVIEWER,
    TEST_COVERAGE_REVIEWER,
)
from tests.evals.models import ReviewAgent, ReviewScenario

_AGENT_DEFS = {
    ReviewAgent.CODE_QUALITY: CODE_QUALITY_REVIEWER,
    ReviewAgent.SECURITY: SECURITY_REVIEWER,
    ReviewAgent.TEST_COVERAGE: TEST_COVERAGE_REVIEWER,
    ReviewAgent.CONTEXT: CONTEXT_REVIEWER,
}

# ANSI colors
_DIM = "\033[2m"
_CYAN = "\033[36m"
_YELLOW = "\033[33m"
_GREEN = "\033[32m"
_RESET = "\033[0m"
_BOLD = "\033[1m"


def _print(msg: str) -> None:
    print(msg, flush=True)


def build_review_prompt(scenario: ReviewScenario) -> str:
    """Build the user prompt that the orchestrator would pass to a review agent."""
    sections = []

    sections.append(f"# PR: {scenario.pr_title}")
    if scenario.pr_description:
        sections.append(f"**Description:** {scenario.pr_description}")

    sections.append("## Diff\n```\n" + scenario.diff + "\n```")

    if scenario.full_files:
        file_sections = []
        for path, content in scenario.full_files.items():
            file_sections.append(f"### {path}\n```\n{content}\n```")
        sections.append("## Full File Context\n" + "\n\n".join(file_sections))

    sections.append(
        "## Instructions\n"
        "Review the diff above and return your findings.\n"
        "All code context is provided above — no need to read files from disk.\n"
        "Lint output: (not available)\n"
        "CI status: (not available)"
    )

    return "\n\n".join(sections)


async def run_agent(
    scenario: ReviewScenario,
    agent: ReviewAgent,
    api_key: str,
) -> str:
    """Run a review agent with its actual production config.

    Uses the agent's own model, tools, and prompt from review_definitions.py.
    Returns the agent's raw text output.
    """
    agent_def = _AGENT_DEFS[agent]

    _print(f"\n{_BOLD}{'─' * 60}{_RESET}")
    _print(f"{_BOLD}  AGENT: {agent.value}{_RESET}")
    _print(f"{_BOLD}  SCENARIO: {scenario.name}{_RESET}")
    _print(f"{_BOLD}  MODEL: {agent_def.model}{_RESET}")
    _print(f"{_BOLD}  TOOLS: {agent_def.tools}{_RESET}")
    _print(f"{_BOLD}{'─' * 60}{_RESET}")

    options = ClaudeAgentOptions(
        model=agent_def.model,
        system_prompt=agent_def.prompt,
        permission_mode="bypassPermissions",
        allowed_tools=agent_def.tools,
    )

    user_prompt = build_review_prompt(scenario)
    text_parts: list[str] = []
    step = 0

    async for message in query(prompt=user_prompt, options=options):
        if isinstance(message, AssistantMessage):
            step += 1
            _print(f"\n{_CYAN}  [Agent Step {step}]{_RESET}")

            for block in message.content:
                if isinstance(block, ThinkingBlock):
                    thinking_preview = block.thinking[:200].replace("\n", " ")
                    _print(f"{_DIM}    thinking: {thinking_preview}...{_RESET}")

                elif isinstance(block, TextBlock):
                    text_parts.append(block.text)
                    text_preview = block.text[:300].replace("\n", "\n    ")
                    _print(f"{_GREEN}    text:{_RESET}")
                    _print(f"    {text_preview}")
                    if len(block.text) > 300:
                        _print(f"    {_DIM}... ({len(block.text)} chars total){_RESET}")

                elif isinstance(block, ToolUseBlock):
                    _print(f"{_YELLOW}    tool: {block.name}({block.input}){_RESET}")

        elif isinstance(message, ResultMessage):
            _print(f"\n{_CYAN}  [Result]{_RESET}")
            _print(f"    turns={message.num_turns}, cost=${message.total_cost_usd or 0:.4f}")
            if message.usage:
                inp = message.usage.get("input_tokens", 0)
                out = message.usage.get("output_tokens", 0)
                _print(f"    tokens: {inp} in / {out} out")
            if message.result:
                text_parts.append(message.result)

    raw = "\n".join(text_parts)
    _print(f"{_BOLD}{'─' * 60}{_RESET}")
    return raw.strip()
