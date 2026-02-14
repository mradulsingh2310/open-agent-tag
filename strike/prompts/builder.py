"""Build the system prompt from text files."""

from __future__ import annotations

from pathlib import Path

from strike.common.config import Settings


def build_system_prompt(config: Settings) -> str:
    prompts_dir = Path(__file__).parent
    sections_dir = prompts_dir / "sections"

    main_prompt = (prompts_dir / "system_prompt.txt").read_text()

    tool_usage = (sections_dir / "tool_usage.txt").read_text()
    pr_awareness = (sections_dir / "pr_awareness.txt").read_text()
    batching = (sections_dir / "batching.txt").read_text()
    confluence_images = (sections_dir / "confluence_images.txt").read_text()
    slack_formatting = (sections_dir / "slack_formatting.txt").read_text()
    queued_messages = (sections_dir / "queued_messages.txt").read_text()

    repo_lines = "\n".join(f"  - **{r.name}**: {r.description}" for r in config.repos)

    full_prompt = (
        main_prompt.format(company_name=config.company_name, repo_lines=repo_lines)
        + "\n\n"
        + tool_usage
        + "\n\n"
        + pr_awareness
        + "\n\n"
        + batching
        + "\n\n"
        + confluence_images
        + "\n\n"
        + slack_formatting
        + "\n\n"
        + queued_messages
    )

    return full_prompt
