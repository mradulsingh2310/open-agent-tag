"""Build the system prompt from text files."""

from __future__ import annotations

from pathlib import Path

from strike.common.config import Settings


def build_system_prompt(config: Settings) -> str:
    """Build the system prompt by loading and combining text files."""
    prompts_dir = Path(__file__).parent
    sections_dir = prompts_dir / "sections"

    # Load main prompt
    main_prompt = (prompts_dir / "system_prompt.txt").read_text()

    # Load sections
    tool_usage = (sections_dir / "tool_usage.txt").read_text()
    pr_awareness = (sections_dir / "pr_awareness.txt").read_text()
    batching = (sections_dir / "batching.txt").read_text()
    confluence_images = (sections_dir / "confluence_images.txt").read_text()
    slack_formatting = (sections_dir / "slack_formatting.txt").read_text()

    # Format repo lines
    repo_lines = "\n".join(
        f"  - **{r.name}**: {r.description}" for r in config.repos
    )

    # Combine all parts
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
    )

    return full_prompt
