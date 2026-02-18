"""Build the system prompt from text files.

Supports both Q&A mode (original) and coding-agent mode.  The prompt is
assembled by concatenating text sections from the ``sections/`` directory.

Plan-mode text is prepended to the *user message* (not the system prompt)
so that it can be toggled mid-session without rebuilding options.
"""

from __future__ import annotations

from pathlib import Path

from strike.common.config import Settings

_PROMPTS_DIR = Path(__file__).parent
_SECTIONS_DIR = _PROMPTS_DIR / "sections"


def _read(name: str) -> str:
    return (_SECTIONS_DIR / name).read_text()


def build_system_prompt(config: Settings) -> str:
    """Assemble the full system prompt.

    Args:
        config: Application settings (repos, company name, etc.).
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
        _read("slack_context.txt"),
        _read("slack_formatting.txt"),
        _read("queued_messages.txt"),
        # Coding agent — always included (agent decides when to use it)
        _read("coding_agent.txt"),
        _read("git_workflow.txt"),
    ]

    return "\n\n".join(sections)


def get_plan_mode_prefix() -> str:
    """Return the plan-mode text to prepend to the user's first message."""
    return _read("plan_mode.txt")
