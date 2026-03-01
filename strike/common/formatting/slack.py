"""Slack mrkdwn formatting helpers."""

from __future__ import annotations

import re


def markdown_to_mrkdwn(text: str) -> str:
    """Convert standard Markdown to Slack mrkdwn.

    Handles the most common divergences between standard Markdown and Slack's
    mrkdwn flavour:
      * Markdown tables  → preformatted code blocks (Slack has no table syntax)
      * **bold**         → *bold*
      * __bold__         → *bold*
      * ## headers       → *bold text* on its own line
      * [text](url)      → <url|text>
      * ![alt](url)      → <url|alt> (images become links)
    """
    # --- 1. Tables → code blocks ---
    text = _convert_tables(text)

    # --- 2. Headers: ## text → *text* ---
    # Must come before bold conversion to avoid double-wrapping
    text = re.sub(r"^#{1,6}\s+(.+)$", r"*\1*", text, flags=re.MULTILINE)

    # --- 3. Bold: **text** or __text__ → *text* ---
    # Handle **text** first (greedy match for double asterisks)
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    # Handle __text__
    text = re.sub(r"__(.+?)__", r"*\1*", text)

    # --- 4. Images: ![alt](url) → <url|alt> (must come before links) ---
    text = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r"<\2|\1>", text)

    # --- 5. Links: [text](url) → <url|text> ---
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"<\2|\1>", text)

    return text


def _convert_tables(text: str) -> str:
    """Find Markdown tables and convert them to preformatted code blocks."""
    lines = text.split("\n")
    result: list[str] = []
    table_buf: list[str] = []
    in_table = False

    for line in lines:
        stripped = line.strip()
        is_table_line = bool(stripped) and stripped.startswith("|") and stripped.endswith("|")
        # Also detect separator rows like |---|---|
        is_separator = bool(re.match(r"^\|[\s\-:|]+\|$", stripped))

        if is_table_line or is_separator:
            if not in_table:
                in_table = True
            # Skip the separator row (| --- | --- |) — it adds no value in text
            if is_separator:
                continue
            table_buf.append(stripped)
        else:
            if in_table:
                result.append(_render_table_as_code(table_buf))
                table_buf = []
                in_table = False
            result.append(line)

    # Flush any trailing table
    if in_table:
        result.append(_render_table_as_code(table_buf))

    return "\n".join(result)


def _render_table_as_code(rows: list[str]) -> str:
    """Render captured table rows as a preformatted Slack code block.

    Calculates column widths and pads cells so the table is neatly aligned
    inside the code block.
    """
    if not rows:
        return ""

    # Parse cells from each row
    parsed: list[list[str]] = []
    for row in rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        parsed.append(cells)

    # Normalise column count
    max_cols = max(len(r) for r in parsed)
    for r in parsed:
        while len(r) < max_cols:
            r.append("")

    # Calculate max width per column
    widths = [0] * max_cols
    for r in parsed:
        for i, cell in enumerate(r):
            widths[i] = max(widths[i], len(cell))

    # Build padded rows
    formatted: list[str] = []
    for r in parsed:
        padded = "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(r))
        formatted.append(padded)

    return "```\n" + "\n".join(formatted) + "\n```"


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
