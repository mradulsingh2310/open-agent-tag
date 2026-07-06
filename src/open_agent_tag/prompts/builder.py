"""Build the system prompt from text files.

The orchestrator prompt is assembled by concatenating a slim routing prompt
with formatting/flow sections.  Domain knowledge lives in sub-agent prompts
(see ``open_agent_tag.agents.definitions``) and ``.claude/skills/`` SKILL.md files.

Plan-mode text is prepended to the *user message* (not the system prompt)
so that it can be toggled mid-session without rebuilding options.
"""

from __future__ import annotations

from pathlib import Path

from open_agent_tag.common.config import Settings
from open_agent_tag.tools.schemas import build_tool_catalog

_PROMPTS_DIR = Path(__file__).parent
_SECTIONS_DIR = _PROMPTS_DIR / "sections"


def _read(name: str) -> str:
    return (_SECTIONS_DIR / name).read_text()


def build_system_prompt(config: Settings, *, is_web: bool = False) -> str:
    """Assemble the orchestrator system prompt.

    Args:
        config: Application settings (repos, company name, etc.).
        is_web: If True, omit Slack-specific formatting instructions.
    """
    repo_lines = "\n".join(f"  - **{r.name}**: {r.description}" for r in config.repos)

    orchestrator_prompt = (_PROMPTS_DIR / "orchestrator_prompt.txt").read_text()

    sections = [
        orchestrator_prompt.format(company_name=config.company_name, repo_lines=repo_lines),
    ]

    if is_web:
        sections.append(_read("web_formatting.txt"))
    else:
        sections.append(_read("slack_formatting.txt"))

    sections.extend([
        _read("queued_messages.txt"),
        _read("batching.txt"),
        _read("ask_user_question.txt"),
        _read("todo_usage.txt"),
        build_tool_catalog(),
    ])

    return "\n\n".join(sections)


def get_plan_mode_prefix() -> str:
    """Return the plan-mode text to prepend to the user's first message."""
    return _read("plan_mode.txt")


def get_plan_review_prompt() -> str:
    """Return the plan-review prompt for the auto-reviewer agent."""
    return _read("plan_review.txt")
