"""Context window HUD formatter for Slack."""

from __future__ import annotations


def _format_tokens(tokens: int) -> str:
    """Format token count compactly: 150k, 1.2M, etc."""
    if tokens >= 1_000_000:
        val = tokens / 1_000_000
        return f"{val:.1f}M" if val % 1 else f"{int(val)}M"
    if tokens >= 1_000:
        val = tokens / 1_000
        return f"{val:.0f}k" if val >= 10 else f"{val:.1f}k"
    return str(tokens)


def format_context_hud(
    input_tokens: int,
    context_window_size: int,
    total_cost_usd: float,
    turn_count: int,
    bar_width: int = 10,
) -> str:
    """Build a one-line context HUD string.

    Returns something like:
        Context ████████░░ 75% (150k/200k) · $0.42 · 12 turns
    """
    pct = (
        min(100, round(input_tokens / context_window_size * 100)) if context_window_size > 0 else 0
    )
    filled = round(pct / 100 * bar_width)
    bar = "\u2588" * filled + "\u2591" * (bar_width - filled)

    tokens_str = f"{_format_tokens(input_tokens)}/{_format_tokens(context_window_size)}"
    cost_str = f"${total_cost_usd:.2f}"
    turns_str = f"{turn_count} turn{'s' if turn_count != 1 else ''}"

    return f"Context {bar} {pct}% ({tokens_str}) \u00b7 {cost_str} \u00b7 {turns_str}"
