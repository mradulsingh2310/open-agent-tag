"""Entry point: boot services, start API server, optionally start Slack listener."""

from __future__ import annotations

import asyncio
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from dotenv import load_dotenv

from open_agent_tag.common.config import DATA_DIR, REPOS_DIR, load_config
from open_agent_tag.infra.telemetry import setup_otel
from open_agent_tag.infra.tracing import setup_mlflow_tracing

load_dotenv()


log = setup_otel()
setup_mlflow_tracing()

WORKTREE_DIR = REPOS_DIR.parent / "worktrees"


async def _start() -> None:
    log.info("Loading configuration...")
    config = load_config()

    # Ensure runtime dirs exist
    DATA_DIR.mkdir(exist_ok=True)
    REPOS_DIR.mkdir(exist_ok=True)
    WORKTREE_DIR.mkdir(exist_ok=True)

    # Start embedded proxy for non-Anthropic models
    if config.nvidia_api_key:
        from open_agent_tag.proxy import start_proxy

        proxy_task = asyncio.create_task(
            start_proxy(
                port=config.proxy_port,
                nvidia_api_key=config.nvidia_api_key,
            )
        )
        log.info("Embedded proxy starting on port %d", config.proxy_port)
    else:
        proxy_task = None
        log.info("No NVIDIA_NIM_API_KEY set — proxy not started")

    # Boot services
    from open_agent_tag.services.confluence import ConfluenceClient
    from open_agent_tag.services.figma import FigmaClient
    from open_agent_tag.services.git_ops import GitOpsService
    from open_agent_tag.services.github import GitHubAppAuth, GitHubClient
    from open_agent_tag.services.repos import RepoManager
    from open_agent_tag.services.worktree import WorktreeManager

    # ── GitHub App authentication (required) ────────────────────────
    if not (config.github_app_id and config.github_app_private_key and config.github_app_installation_id):
        raise RuntimeError(
            "GitHub App credentials are required. Set GITHUB_APP_ID, "
            "GITHUB_APP_PRIVATE_KEY, and GITHUB_APP_INSTALLATION_ID."
        )

    github_app_auth = GitHubAppAuth(
        app_id=config.github_app_id,
        private_key=config.github_app_private_key,
        installation_id=config.github_app_installation_id,
    )
    token_provider = github_app_auth.get_token
    bot_username = await github_app_auth.get_bot_username()
    log.info("GitHub App auth ready (bot=%s)", bot_username)

    github_client = GitHubClient(config.repos, github_app_auth)
    git_ops = GitOpsService(github_client=github_client)
    log.info("GitHub client ready")

    repo_manager = RepoManager(config.repos, REPOS_DIR, token_provider=token_provider)
    await repo_manager.sync_all()
    log.info("Repos synced")

    confluence_client = ConfluenceClient(config)
    if await confluence_client.verify():
        log.info("Confluence client ready")
    else:
        log.warning(
            "Confluence client started but auth verification FAILED — "
            "Confluence tools will return errors until credentials are fixed"
        )

    from open_agent_tag.services.release_notes import ReleaseNotesGenerator
    from open_agent_tag.tools import ToolDispatcher

    agent_dispatcher = ToolDispatcher(
        repo_manager=repo_manager,
        confluence_client=confluence_client,
        figma_client=None,
        memory=None,
        github_client=github_client,
    )
    release_notes_generator = ReleaseNotesGenerator(
        config=config,
        github_client=github_client,
        confluence_client=confluence_client,
        agent_dispatcher=agent_dispatcher,
    )
    log.info("Release notes generator ready")

    figma_client = FigmaClient(config)
    log.info("Figma client ready")

    slack_context_client = None
    if config.slack_user_token:
        from open_agent_tag.services.slack import SlackContextClient
        from open_agent_tag.services.slack.config import SlackContextSettings

        ctx_settings = SlackContextSettings(**config.slack_context_settings)
        slack_context_client = SlackContextClient(
            bot_token=config.slack_bot_token,
            user_token=config.slack_user_token,
            anthropic_api_key=config.anthropic_api_key,
            channels=config.slack_channels,
            settings=ctx_settings,
        )
        if await slack_context_client.verify():
            log.info("Slack context client ready")
        else:
            log.warning("Slack context client auth FAILED — Slack tools may return errors")
    else:
        log.info("SLACK_USER_TOKEN not set — Slack context tools will be unavailable")

    # Worktree manager for coding workflow
    worktree_manager = WorktreeManager(
        base_repos=str(REPOS_DIR),
        worktree_root=str(WORKTREE_DIR),
        token_provider=token_provider,
    )
    log.info("Worktree manager ready (base=%s, root=%s)", REPOS_DIR, WORKTREE_DIR)

    # Build ToolDispatcher + MCP server (shared between Slack and API)
    from open_agent_tag.agents.sdk_session import SDKSessionManager
    from open_agent_tag.db.engine import AsyncSessionFactory
    from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore
    from open_agent_tag.services.memory import PostgresMemoryStore
    from open_agent_tag.tools.dispatcher import ToolDispatcher
    from open_agent_tag.tools.mcp_server import create_open_agent_tag_mcp_server

    memory = PostgresMemoryStore(AsyncSessionFactory)
    log.info("Memory store ready (PostgreSQL)")

    # Optional service clients needed by the dispatcher
    jam_client = None
    if config.jam_api_key:
        from open_agent_tag.services.jam.client import JamClient

        jam_client = JamClient(api_key=config.jam_api_key)

    grafana_client = None
    if config.grafana_url and config.grafana_token:
        from open_agent_tag.services.grafana.client import GrafanaClient

        grafana_client = GrafanaClient(url=config.grafana_url, token=config.grafana_token)

    lucid_export_client = None
    if config.lucid_api_key:
        from open_agent_tag.services.lucid.client import LucidExportClient

        lucid_export_client = LucidExportClient(api_key=config.lucid_api_key)

    # Lucid MCP token manager (headless OAuth refresh)
    lucid_token_manager = None
    if config.lucid_mcp_refresh_token and config.lucid_mcp_client_id:
        from open_agent_tag.services.lucid.oauth import LucidTokenManager

        lucid_token_manager = LucidTokenManager(
            client_id=config.lucid_mcp_client_id,
            client_secret=config.lucid_mcp_client_secret,
            refresh_token=config.lucid_mcp_refresh_token,
            token_cache_path=DATA_DIR / "lucid_tokens.json",
        )
        try:
            await lucid_token_manager.get_access_token()
            log.info("Lucid MCP token manager ready")
        except Exception:
            log.warning("Lucid MCP token refresh failed — Lucid MCP tools will be unavailable", exc_info=True)
            await lucid_token_manager.close()
            lucid_token_manager = None

    # Lucid MCP client (connects to Lucid's MCP server for diagram creation)
    lucid_mcp = None
    if lucid_token_manager:
        from open_agent_tag.services.lucid.mcp_client import LucidMcpClient

        lucid_mcp = LucidMcpClient(
            server_url=config.lucid_mcp_url,
            token_manager=lucid_token_manager,
        )
        try:
            await lucid_mcp.connect()
            log.info("Lucid MCP client ready — tools: %s", lucid_mcp.get_tool_names())
        except Exception:
            log.warning("Lucid MCP client connection failed", exc_info=True)
            lucid_mcp = None

    # Review tools service (worktree-based deep review)
    review_tools = None
    if worktree_manager and github_client:
        from open_agent_tag.services.review_tools import ReviewToolsService

        review_tools = ReviewToolsService(
            worktree_manager=worktree_manager,
            github_client=github_client,
            config=config,
            session_factory=AsyncSessionFactory,
        )
        log.info("ReviewToolsService ready")

    dispatcher = ToolDispatcher(
        repo_manager=repo_manager,
        confluence_client=confluence_client,
        figma_client=figma_client,
        memory=memory,
        github_client=github_client,
        slack_context_client=slack_context_client,
        jam_client=jam_client,
        grafana_client=grafana_client,
        lucid_export_client=lucid_export_client,
        lucid_mcp=lucid_mcp,
        session_factory=AsyncSessionFactory,
        review_tools=review_tools,
    )
    log.info("ToolDispatcher ready")

    mcp_server = create_open_agent_tag_mcp_server(
        dispatcher,
        worktree_manager=worktree_manager,
        git_ops=git_ops,
    )
    log.info("MCP server ready")

    # Session store + SDK session manager (shared between Slack and API)
    session_store = PostgresSessionStore(AsyncSessionFactory)
    log.info("Session store ready (PostgreSQL)")

    sdk_manager = SDKSessionManager(session_store=session_store)
    log.info("SDK session manager ready")

    # Title generator (Haiku-based, for web/desktop conversations)
    from open_agent_tag.common.config.settings import open_agent_tag_settings
    from open_agent_tag.services.title_generator import TitleGenerator

    title_generator = TitleGenerator(
        api_key=config.anthropic_api_key,
        model=open_agent_tag_settings.title_generation_model,
    )
    log.info(
        "Title generator ready (model=%s)",
        open_agent_tag_settings.title_generation_model,
    )

    # PR content generator (title + description, Haiku-based)
    from open_agent_tag.services.pr_content_generator import PRContentGenerator

    pr_content_generator = PRContentGenerator(
        api_key=config.anthropic_api_key,
        model=open_agent_tag_settings.title_generation_model,
    )
    log.info("PR content generator ready")

    # Review session manager for webhook-triggered reviews
    from open_agent_tag.infra.review_session import WebhookReviewSessionManager

    review_session_manager = WebhookReviewSessionManager()
    log.info("Webhook review session manager ready")

    # Build AppServices container (shared between API and Slack)
    from open_agent_tag.services.app_services import AppServices

    services = AppServices(
        config=config,
        dispatcher=dispatcher,
        mcp_server=mcp_server,
        session_store=session_store,
        sdk_manager=sdk_manager,
        session_factory=AsyncSessionFactory,
        worktree_manager=worktree_manager,
        repo_manager=repo_manager,
        git_ops=git_ops,
        memory=memory,
        title_generator=title_generator,
        pr_content_generator=pr_content_generator,
        confluence_client=confluence_client,
        figma_client=figma_client,
        github_client=github_client,
        slack_context_client=slack_context_client,
    )
    log.info("AppServices ready")

    # Start API server (health + webhook + API routes, all on one port)
    from open_agent_tag.api.app import start_api_server

    api_task = asyncio.create_task(
        start_api_server(
            services,
            webhook_secret=config.github_app_webhook_secret,
            release_notes_generator=release_notes_generator,
            github_client=github_client,
            config=config,
            bot_username=bot_username,
            review_session_manager=review_session_manager,
            worktree_manager=worktree_manager,
            git_ops=git_ops,
            mcp_server=mcp_server,
            repo_manager=repo_manager,
            session_factory=AsyncSessionFactory,
        )
    )
    log.info(
        "API server starting on %s:%d",
        config.api_host if hasattr(config, "api_host") else "0.0.0.0",
        config.api_port if hasattr(config, "api_port") else 8080,
    )

    # Start Slack (conditional — only if SLACK_BOT_TOKEN is configured)
    try:
        if config.slack_bot_token:
            from open_agent_tag.handlers.slack import start_slack

            log.info("Starting Slack listener...")
            await start_slack(
                config,
                repo_manager=repo_manager,
                confluence_client=confluence_client,
                figma_client=figma_client,
                github_client=github_client,
                worktree_manager=worktree_manager,
                git_ops=git_ops,
                slack_context_client=slack_context_client,
                dispatcher=dispatcher,
                mcp_server=mcp_server,
                session_store=session_store,
                sdk_manager=sdk_manager,
                session_factory=AsyncSessionFactory,
                title_generator=title_generator,
            )
        else:
            log.warning("SLACK_BOT_TOKEN not set — Slack listener not started (API-only mode)")
            # In API-only mode, keep running until cancelled
            await api_task
    finally:
        api_task.cancel()
        try:
            await api_task
        except asyncio.CancelledError:
            pass
        if proxy_task:
            proxy_task.cancel()
            try:
                await proxy_task
            except asyncio.CancelledError:
                pass
        if github_client:
            await github_client.close()
        if slack_context_client:
            await slack_context_client.close()
        await confluence_client.close()
        await figma_client.close()


def main() -> None:
    # Run Alembic migrations before the event loop starts (idempotent)
    alembic_ini = Path(__file__).resolve().parent / "db" / "migrations" / "alembic.ini"
    alembic_cfg = AlembicConfig(str(alembic_ini))
    alembic_command.upgrade(alembic_cfg, "head")
    log.info("Database migrations applied")

    asyncio.run(_start())


if __name__ == "__main__":
    main()
