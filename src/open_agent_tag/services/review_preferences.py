"""Review preferences service — materializes team preferences from DB into worktree."""

from __future__ import annotations

import os
from datetime import datetime

from open_agent_tag.db.models.review_preference import ReviewPreference


def _format_source(pref: ReviewPreference) -> str:
    """Format the source attribution for a preference."""
    date_str = pref.source_date.strftime("%Y-%m-%d")
    return f"[source: @{pref.source_author} on PR #{pref.source_pr}, {date_str}]"


def render_review_md(repo: str, preferences: list[ReviewPreference]) -> str:
    """Render preferences into markdown content for .claude/review/review.md."""
    ignore = [p for p in preferences if p.action == "ignore" and p.status == "active"]
    always = [
        p for p in preferences if p.action == "always_flag" and p.status == "active"
    ]
    conventions = [
        p for p in preferences if p.action == "convention" and p.status == "active"
    ]
    disputed = [p for p in preferences if p.status == "disputed"]

    lines = [f"# Review Preferences for {repo}", ""]

    if ignore:
        lines.append(
            "## Patterns to IGNORE (team has explicitly said these are not issues)"
        )
        for p in ignore:
            lines.append(f"- {p.pattern} — {p.reason} {_format_source(p)}")
        lines.append("")

    if always:
        lines.append("## Patterns to ALWAYS flag")
        for p in always:
            lines.append(f"- {p.pattern} — {p.reason} {_format_source(p)}")
        lines.append("")

    if conventions:
        lines.append("## Conventions")
        for p in conventions:
            lines.append(f"- {p.pattern} — {p.reason} {_format_source(p)}")
        lines.append("")

    if disputed:
        lines.append("## Disputed (agents should use default judgment)")
        for p in disputed:
            dispute_info = (
                f"@{p.disputed_by} says: {p.disputed_reason}"
                if p.disputed_by
                else "unresolved"
            )
            date_str = p.source_date.strftime("%Y-%m-%d")
            lines.append(
                f"- {p.pattern}: @{p.source_author} says {p.reason}, "
                f"{dispute_info} [since {date_str}]"
            )
        lines.append("")

    if not any([ignore, always, conventions, disputed]):
        lines.append("No team preferences recorded yet.")
        lines.append("")

    return "\n".join(lines)


def materialize_review_md(
    worktree_path: str,
    repo: str,
    preferences: list[ReviewPreference],
) -> str | None:
    """Write .claude/review/review.md into the worktree.

    Returns the file path if written, None if no preferences exist.
    """
    if not preferences:
        return None

    content = render_review_md(repo, preferences)

    review_dir = os.path.join(worktree_path, ".claude", "review")
    os.makedirs(review_dir, exist_ok=True)

    file_path = os.path.join(review_dir, "review.md")
    with open(file_path, "w") as f:
        f.write(content)

    return file_path
