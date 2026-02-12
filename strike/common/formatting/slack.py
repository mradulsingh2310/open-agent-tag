"""Slack mrkdwn formatting helpers."""

from __future__ import annotations


def truncate(text: str, max_chars: int = 3000) -> str:
    """Truncate text to fit Slack's message limits, preserving whole lines."""
    if len(text) <= max_chars:
        return text

    truncated = text[:max_chars]
    # Cut at last newline to avoid breaking mid-line
    last_nl = truncated.rfind("\n")
    if last_nl > max_chars // 2:
        truncated = truncated[:last_nl]

    return truncated + "\n\n_... (response truncated)_"


def format_code_link(repo: str, path: str, line: int | None = None) -> str:
    """Format a code file reference as `repo/path:Lnn`."""
    ref = f"`{repo}/{path}"
    if line:
        ref += f":L{line}"
    ref += "`"
    return ref


def escape_mrkdwn(text: str) -> str:
    """Escape special Slack mrkdwn characters in user-supplied text."""
    for char in ["&", "<", ">"]:
        text = text.replace(char, f"&{'amp' if char == '&' else 'lt' if char == '<' else 'gt'};")
    return text
