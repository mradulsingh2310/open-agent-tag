"""Build the system prompt from text files.

Supports both Q&A mode (original) and coding-agent mode (with optional
plan-mode constraint).  The prompt is assembled by concatenating text
sections from the ``sections/`` directory.
"""

from __future__ import annotations

from pathlib import Path

from strike.common.config import Settings

_PROMPTS_DIR = Path(__file__).parent
_SECTIONS_DIR = _PROMPTS_DIR / "sections"


def _read(name: str) -> str:
    return (_SECTIONS_DIR / name).read_text()


def build_system_prompt(
    config: Settings,
    *,
    plan_mode: bool = False,
) -> str:
    """Assemble the full system prompt.

    Args:
        config: Application settings (repos, company name, etc.).
        plan_mode: If True, append the plan-mode constraint section that
            forces the agent to present a plan before writing code.
    """
    repo_lines = "\n".join(
        f"  - **{r.name}**: {r.description}" for r in config.repos
    )

    main_prompt = (_PROMPTS_DIR / "system_prompt.txt").read_text()

    sections = [
        main_prompt.format(company_name=config.company_name, repo_lines=repo_lines),
        _read("tool_usage.txt"),
        _read("pr_awareness.txt"),
        _read("batching.txt"),
        _read("confluence_images.txt"),
        _read("slack_formatting.txt"),
        _read("queued_messages.txt"),
        # Coding agent — always included (agent decides when to use it)
        _read("coding_agent.txt"),
        _read("git_workflow.txt"),
    ]

    if plan_mode:
        sections.append(_read("plan_mode.txt"))

    return "\n\n".join(sections)
