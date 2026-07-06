"""Shared application services container.

Created once in main.py and passed to both the FastAPI app factory and
the Slack handler. Holds all services that are shared between transports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from open_agent_tag.agents.sdk_session import SDKSessionManager
from open_agent_tag.common.config import Settings
from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore
from open_agent_tag.services.memory import PostgresMemoryStore
from open_agent_tag.services.pr_content_generator import PRContentGenerator
from open_agent_tag.services.title_generator import TitleGenerator
from open_agent_tag.services.worktree import WorktreeManager
from open_agent_tag.tools.dispatcher import ToolDispatcher


@dataclass
class AppServices:
    """Holds all shared services for the Open Agent Tag application.

    Created once at boot in main.py. Passed to:
      - create_app() for the FastAPI API server
      - start_slack() for the Slack handler
    """

    config: Settings
    dispatcher: ToolDispatcher
    mcp_server: Any
    session_store: PostgresSessionStore
    sdk_manager: SDKSessionManager
    session_factory: async_sessionmaker | None = None
    worktree_manager: WorktreeManager | None = None
    repo_manager: Any = None
    git_ops: Any = None

    # Optional service clients (may be None if not configured)
    memory: PostgresMemoryStore | None = None
    title_generator: TitleGenerator | None = None
    pr_content_generator: PRContentGenerator | None = None
    confluence_client: Any = None
    figma_client: Any = None
    github_client: Any = None
    slack_context_client: Any = None
