"""Shared application services container.

Created once in main.py and passed to both the FastAPI app factory and
the Slack handler. Holds all services that are shared between transports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from strike.agents.sdk_session import SDKSessionManager
from strike.common.config import Settings
from strike.db.repositories.session_data_repo import PostgresSessionStore
from strike.services.memory import PostgresMemoryStore
from strike.services.pr_content_generator import PRContentGenerator
from strike.services.title_generator import TitleGenerator
from strike.services.worktree import WorktreeManager
from strike.tools.dispatcher import ToolDispatcher


@dataclass
class AppServices:
    """Holds all shared services for the Strike application.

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
