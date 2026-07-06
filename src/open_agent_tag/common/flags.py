"""Parse user-facing flags from Slack messages.

Supports flags like ``--plan``, ``--interim``, ``--model sonnet``, ``--repo backend``,
``--branch feature/auth``, and ``--pr 142``.  Flags are stripped from the
original message and the remaining text is returned as ``raw_query``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

VALID_MODELS = {"opus", "sonnet", "haiku", "kimi-k2.5"}

# Flags that consume the next token as their value.
_VALUE_FLAGS = {"--model", "--repo", "--branch", "--pr"}

# Boolean-only flags (no value consumed).
_BOOL_FLAGS = {"--plan", "--exit-plan", "--thinking", "--interim"}


@dataclass
class MessageFlags:
    """Parsed flags extracted from a Slack message."""

    plan_mode: bool = False
    exit_plan: bool = False
    thinking: bool = False
    interim: bool = False
    model: str | None = None
    repo: str | None = None
    branch: str | None = None
    pr_number: int | None = None
    thinking_budget: str | None = None  # "low" | "medium" | "high"
    raw_query: str = ""
    plan_text: str | None = None  # Plan text to save to worktree on approval


def parse_message_flags(text: str) -> MessageFlags:
    """Parse ``--flag`` style options out of *text* and return a `MessageFlags`.

    Flags can appear anywhere in the message.  After extraction the remaining
    tokens are re-joined (with single-space separation and leading/trailing
    whitespace removed) into ``raw_query``.
    """

    tokens = text.split()
    flags = MessageFlags()
    remaining: list[str] = []

    i = 0
    while i < len(tokens):
        token_lower = tokens[i].lower()

        # Boolean flag ---------------------------------------------------
        if token_lower in _BOOL_FLAGS:
            if token_lower == "--plan":
                flags.plan_mode = True
            elif token_lower == "--exit-plan":
                flags.exit_plan = True
            elif token_lower == "--thinking":
                flags.thinking = True
            elif token_lower == "--interim":
                flags.interim = True
            i += 1
            continue

        # Value flags ----------------------------------------------------
        if token_lower in _VALUE_FLAGS:
            # If there is no next token, silently ignore.
            if i + 1 >= len(tokens):
                i += 1
                continue

            value = tokens[i + 1]

            # Don't consume a value that looks like another flag.
            if value.lower().startswith("--"):
                i += 1
                continue

            if token_lower == "--model":
                val = value.lower()
                if val in VALID_MODELS or "/" in value:
                    flags.model = val if val in VALID_MODELS else value
                    i += 2
                    continue
                else:
                    remaining.append(value)
                    i += 2
                    continue

            if token_lower == "--repo":
                flags.repo = value
                i += 2
                continue

            if token_lower == "--branch":
                flags.branch = value
                i += 2
                continue

            if token_lower == "--pr":
                try:
                    flags.pr_number = int(value)
                except ValueError:
                    # Non-numeric — keep value in raw_query.
                    remaining.append(value)
                i += 2
                continue

        # Regular token --------------------------------------------------
        remaining.append(tokens[i])
        i += 1

    flags.raw_query = " ".join(remaining).strip()
    return flags
