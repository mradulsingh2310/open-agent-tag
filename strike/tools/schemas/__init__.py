"""Tool schemas aggregation."""

from __future__ import annotations

from typing import Any

from strike.tools.schemas.code import CODE_TOOLS
from strike.tools.schemas.confluence import CONFLUENCE_TOOLS
from strike.tools.schemas.figma import FIGMA_TOOLS
from strike.tools.schemas.github import GITHUB_TOOLS
from strike.tools.schemas.memory import MEMORY_TOOLS
from strike.tools.schemas.slack import SLACK_TOOLS

TOOL_SCHEMAS: list[dict[str, Any]] = (
    CODE_TOOLS + CONFLUENCE_TOOLS + FIGMA_TOOLS + MEMORY_TOOLS + GITHUB_TOOLS + SLACK_TOOLS
)

__all__ = ["TOOL_SCHEMAS"]
