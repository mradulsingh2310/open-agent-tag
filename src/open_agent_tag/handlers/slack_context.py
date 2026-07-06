"""SlackAppContext — shared state for all Slack handler modules.

Replaces the 10+ module-level globals that were previously scattered
across handlers/slack.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from open_agent_tag.agents.sdk_session import SDKSessionManager
from open_agent_tag.common.config import Settings
from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore
from open_agent_tag.services.team_auth import TeamAuth
from open_agent_tag.services.title_generator import TitleGenerator
from open_agent_tag.services.worktree import WorktreeManager
from open_agent_tag.tools.dispatcher import ToolDispatcher


@dataclass
class SlackAppContext:
    """Shared context passed to all Slack event/action handlers."""

    bot_user_id: str
    config: Settings
    dispatcher: ToolDispatcher
    sdk_manager: SDKSessionManager
    mcp_server: Any
    worktree_manager: WorktreeManager | None = None
    repo_manager: Any = None
    team_auth: TeamAuth | None = None
    session_store: PostgresSessionStore | None = None
    session_factory: async_sessionmaker | None = None
    title_generator: TitleGenerator | None = None
