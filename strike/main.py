"""Entry point: boot services and start Slack listener."""

from __future__ import annotations

import asyncio

from dotenv import load_dotenv

load_dotenv()

from strike.handlers.slack import start_slack
from strike.infra.health import start_health_server
from strike.infra.telemetry import setup_otel
from strike.infra.tracing import setup_mlflow_tracing
from strike.common.config import DATA_DIR, REPOS_DIR, load_config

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
        from strike.proxy import start_proxy
        proxy_task = asyncio.create_task(
            start_proxy(
                port=config.proxy_port,
                nvidia_api_key=config.nvidia_api_key,
                model=config.default_proxy_model,
            )
        )
        log.info("Embedded proxy starting on port %d", config.proxy_port)
    else:
        proxy_task = None
        log.info("No NVIDIA_NIM_API_KEY set — proxy not started")

    # Boot services
    from strike.services.confluence import ConfluenceClient
    from strike.services.figma import FigmaClient
    from strike.services.github import GitHubClient
    from strike.services.git_ops import GitOpsService
    from strike.services.memory import MemoryStore
    from strike.services.repos import RepoManager
    from strike.services.worktree import WorktreeManager

    memory = MemoryStore(DATA_DIR / "strike.db")
    await memory.initialize()
    log.info("Memory store ready")

    repo_manager = RepoManager(
        config.repos, REPOS_DIR, github_token=config.github_token
    )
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

    figma_client = FigmaClient(config)
    log.info("Figma client ready")

    slack_context_client = None
    if config.slack_user_token:
        from strike.services.slack import SlackContextClient
        from strike.services.slack.config import SlackContextSettings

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

    github_client = None
    release_notes_generator = None
    git_ops = None
    if config.github_token:
        github_client = GitHubClient(config.repos, config.github_token)
        git_ops = GitOpsService(github_token=config.github_token)
        log.info("GitHub PR client ready")

        from strike.services.release_notes import ReleaseNotesGenerator
        from strike.tools import ToolDispatcher

        agent_dispatcher = ToolDispatcher(
            repo_manager=repo_manager,
            confluence_client=None,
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
    else:
        log.warning("GITHUB_TOKEN not set — PR tools will be unavailable")

    # Worktree manager for coding workflow
    worktree_manager = WorktreeManager(
        base_repos=str(REPOS_DIR),
        worktree_root=str(WORKTREE_DIR),
    )
    log.info("Worktree manager ready (base=%s, root=%s)", REPOS_DIR, WORKTREE_DIR)

    # Start health-check + webhook server (used by ECS Fargate)
    health_runner = await start_health_server(
        webhook_secret=config.webhook_secret,
        release_notes_generator=release_notes_generator,
        github_client=github_client,
        config=config,
    )

    # Start Slack
    log.info("Starting Slack listener...")
    try:
        await start_slack(
            config,
            repo_manager=repo_manager,
            memory=memory,
            confluence_client=confluence_client,
            figma_client=figma_client,
            github_client=github_client,
            worktree_manager=worktree_manager,
            git_ops=git_ops,
            slack_context_client=slack_context_client,
        )
    finally:
        if proxy_task:
            proxy_task.cancel()
            try:
                await proxy_task
            except asyncio.CancelledError:
                pass
        await health_runner.cleanup()
        if github_client:
            await github_client.close()
        if slack_context_client:
            await slack_context_client.close()
        await confluence_client.close()
        await figma_client.close()
        await memory.close()


def main() -> None:
    asyncio.run(_start())


if __name__ == "__main__":
    main()
