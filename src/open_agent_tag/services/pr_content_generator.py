"""LLM-powered PR title and description generation using Claude Haiku.

Uses a single structured-output call to generate both title (Conventional Commits)
and a rich description from the full PR diff.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import anthropic
import structlog

log = structlog.get_logger("open_agent_tag.services.pr_content_generator")

_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts" / "sections"
_SYSTEM_PROMPT = (_PROMPTS_DIR / "pr_content_generation.txt").read_text()

_USER_TEMPLATE = """\
PR metadata:
- Current title: {current_title}
- Current description: {current_description}
- Author: {author}
- Branch: {head_branch} → {base_branch}
- Files changed: {file_count}
- Additions: +{additions}, Deletions: -{deletions}

Full diff of all changed files:
{diff}

Generate the title and description now."""

_TOOL_SCHEMA = {
    "name": "pr_content",
    "description": "Structured PR title and description output",
    "input_schema": {
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "PR title in Conventional Commits format. Max 72 chars. Imperative mood, lowercase after colon, no period.",
            },
            "description": {
                "type": "string",
                "description": "Full PR description in GitHub Markdown with ## What, ## Changes, and ## Tests sections.",
            },
        },
        "required": ["title", "description"],
    },
}

_TIMEOUT_SECONDS = 45.0


class PRContentGenerator:
    """Generates PR titles and descriptions via a single Claude Haiku call."""

    def __init__(self, api_key: str, model: str = "claude-haiku-4-5-20251001") -> None:
        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model

    async def generate(
        self,
        diff: str,
        current_title: str = "",
        current_description: str = "",
        author: str = "",
        head_branch: str = "",
        base_branch: str = "",
        file_count: int = 0,
        additions: int = 0,
        deletions: int = 0,
    ) -> dict[str, str]:
        """Generate both title and description in one call.

        Returns {"title": "...", "description": "..."}.
        On failure, returns sensible fallbacks.
        """
        fallback_title = current_title or f"PR (branch {head_branch})"
        fallback_desc = f"## Changes\n\nThis PR modifies {file_count} files (+{additions}/-{deletions})."

        try:
            user_msg = _USER_TEMPLATE.format(
                diff=_truncate(diff, 80_000),
                current_title=current_title or "(none)",
                current_description=current_description or "(none)",
                author=author or "unknown",
                head_branch=head_branch or "unknown",
                base_branch=base_branch or "unknown",
                file_count=file_count,
                additions=additions,
                deletions=deletions,
            )

            response = await asyncio.wait_for(
                self._client.messages.create(
                    model=self._model,
                    max_tokens=4096,
                    system=_SYSTEM_PROMPT,
                    tools=[_TOOL_SCHEMA],
                    tool_choice={"type": "tool", "name": "pr_content"},
                    messages=[{"role": "user", "content": user_msg}],
                ),
                timeout=_TIMEOUT_SECONDS,
            )

            # Extract structured output from tool_use block
            for block in response.content:
                if block.type == "tool_use" and block.name == "pr_content":
                    title = block.input.get("title", fallback_title).strip().strip("\"'")
                    description = block.input.get("description", fallback_desc).strip()

                    if len(title) > 72:
                        title = title[:72]

                    log.info("pr_content_gen.success", title=title, desc_len=len(description))
                    return {"title": title, "description": description}

            log.warning("pr_content_gen.no_tool_use")
            return {"title": fallback_title, "description": fallback_desc}

        except asyncio.TimeoutError:
            log.warning("pr_content_gen.timeout")
            return {"title": fallback_title, "description": fallback_desc}
        except Exception:
            log.exception("pr_content_gen.error")
            return {"title": fallback_title, "description": fallback_desc}


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[:max_len] + "\n\n... (truncated)"
