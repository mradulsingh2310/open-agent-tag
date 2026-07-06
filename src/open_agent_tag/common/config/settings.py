"""Load environment variables and parse repos.yaml into typed config."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

from open_agent_tag.common.llm_settings import (
    DEFAULT_CHANGELOG_MODEL,
    DEFAULT_CHANGELOG_TRIAGE_MODEL,
    DEFAULT_MODEL,
    DEFAULT_PROXY_MODEL,
    DEFAULT_VISION_MODEL,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent.parent
DATA_DIR = ROOT_DIR / "data"
REPOS_DIR = ROOT_DIR / "repos"


# ── Pydantic-based settings for new DB/API layer ─────────────────────────


class OpenAgentTagSettings(BaseSettings):
    """Settings for the database and API layer.

    Loaded from environment variables / .env file.
    The existing ``Settings`` dataclass above is untouched — this class
    covers only the new PostgreSQL + API surface introduced in Phase 1.
    """

    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/open_agent_tag"
    database_pool_size: int = 5
    database_max_overflow: int = 10
    database_schema: str = "open_agent_tag_schema"

    # Lakebase (Databricks Postgres) — set lakebase_enabled=true to use OAuth token auth
    lakebase_enabled: bool = False
    lakebase_endpoint: str = ""  # e.g. projects/open-agent-tag-dev/branches/production/endpoints/primary
    lakebase_profile: str = ""  # Databricks CLI profile for Lakebase auth (leave empty for env-based auth)
    databricks_host: str = ""  # e.g. https://dbc-4150879c-a740.cloud.databricks.com

    # Snowflake ID
    snowflake_instance_id: int = 1

    # API Server
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    # CORS — extra origins beyond localhost (e.g. ngrok tunnels)
    # Set as a JSON array in .env: CORS_ALLOWED_ORIGINS=["https://your-tunnel.ngrok-free.app"]
    cors_allowed_origins: list[str] = []

    # Title generation
    title_generation_model: str = "claude-haiku-4-5-20251001"

    # JumpCloud OIDC
    jumpcloud_issuer: str = "https://oauth.id.jumpcloud.com/"
    jumpcloud_jwks_url: str = "https://oauth.id.jumpcloud.com/.well-known/jwks.json"
    jumpcloud_audience: str = "open-agent-tag-api"
    jumpcloud_engineering_group: str = ""


open_agent_tag_settings = OpenAgentTagSettings()


@dataclass
class ChangelogAppConfig:
    name: str
    staging_workflow: str
    staging_url: str = ""
    in_depth_testing: bool = False
    paths: list[str] = field(default_factory=list)


@dataclass
class ChangelogConfig:
    enabled: bool = False
    staging_workflow: str = ""
    apps: list[ChangelogAppConfig] = field(default_factory=list)
    staging_url: str = ""
    in_depth_testing: bool = False


@dataclass
class ReviewConfig:
    lint_commands: list[str] = field(default_factory=list)
    language: str = ""


@dataclass
class RepoConfig:
    name: str
    url: str
    branch: str
    description: str
    slug: str = ""
    changelog: ChangelogConfig | None = None
    review: ReviewConfig | None = None


@dataclass
class Settings:
    # Slack
    slack_bot_token: str
    slack_app_token: str

    # Anthropic
    anthropic_api_key: str

    # Confluence
    confluence_base_url: str
    confluence_email: str
    confluence_api_token: str

    # Figma
    figma_access_token: str
    figma_team_id: str

    # GitHub App
    github_app_id: str = ""
    github_app_private_key: str = ""
    github_app_installation_id: str = ""
    github_app_webhook_secret: str = ""

    # NVIDIA NIM proxy
    nvidia_api_key: str = ""
    proxy_port: int = 8082
    default_proxy_model: str = DEFAULT_PROXY_MODEL

    # Company
    company_name: str = "Your company name"

    # Repos
    repos: list[RepoConfig] = field(default_factory=list)

    # Agent settings
    claude_model: str = DEFAULT_MODEL
    claude_vision_model: str = DEFAULT_VISION_MODEL
    max_tool_rounds: int = 30

    # Model pricing (USD per million tokens) — used for OTel cost metrics
    model_pricing: dict[str, dict[str, float]] = field(default_factory=dict)

    # Sandbox
    sandbox_enabled: bool = True
    sandbox_excluded_commands: list[str] = field(
        default_factory=lambda: [
            "git",
            "mvn",
            "poetry",
            "buf",
            "java",
            "javac",
            "pytest",
        ]
    )

    # LSP plugins — each entry is a local plugin directory containing .lsp.json
    lsp_plugin_dirs: list[str] = field(default_factory=list)
    lsp_enabled: bool = True

    # Changelog / release notes
    changelog_model: str = DEFAULT_CHANGELOG_MODEL
    changelog_triage_model: str = DEFAULT_CHANGELOG_TRIAGE_MODEL
    changelog_max_tool_rounds: int = 15
    confluence_changelog_parent_id: str = ""

    # Slack context (search, threads, images)
    slack_user_token: str = ""
    slack_channels: list = field(default_factory=list)
    slack_context_settings: dict = field(default_factory=dict)

    # Session TTL (for PostgresSessionStore cleanup)
    session_ttl_days: int = 30

    # Team authorization for coding features
    allowed_coding_usergroup_id: str = ""

    # Jam.dev
    jam_api_key: str = ""

    # Grafana
    grafana_url: str = ""
    grafana_token: str = ""

    # Lucid Charts
    lucid_api_key: str = ""  # REST API key (kept for PNG export)
    lucid_mcp_url: str = "https://mcp.lucid.app/mcp"
    lucid_mcp_client_id: str = ""
    lucid_mcp_client_secret: str = ""
    lucid_mcp_refresh_token: str = ""

    # Bug automation
    bug_report_channel_id: str = ""


def _require_env(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise EnvironmentError(f"Missing required env var: {key}")
    return val


def load_config() -> Settings:
    load_dotenv(ROOT_DIR / ".env")

    repos_yaml = ROOT_DIR / "config" / "repos.yaml"
    with open(repos_yaml) as f:
        raw = yaml.safe_load(f)

    repos = []
    for r in raw.get("repos", []):
        changelog = None
        cl_raw = r.get("changelog")
        if cl_raw and cl_raw.get("enabled"):
            apps = [
                ChangelogAppConfig(
                    name=a["name"],
                    staging_workflow=a["staging_workflow"],
                    staging_url=a.get("staging_url", ""),
                    in_depth_testing=a.get("in_depth_testing", False),
                    paths=a.get("paths", []),
                )
                for a in cl_raw.get("apps", [])
            ]
            changelog = ChangelogConfig(
                enabled=True,
                staging_workflow=cl_raw.get("staging_workflow", ""),
                apps=apps,
                staging_url=cl_raw.get("staging_url", ""),
                in_depth_testing=cl_raw.get("in_depth_testing", False),
            )
        review = None
        rv_raw = r.get("review")
        if rv_raw:
            review = ReviewConfig(
                lint_commands=rv_raw.get("lint_commands", []),
                language=rv_raw.get("language", ""),
            )
        repos.append(
            RepoConfig(
                name=r["name"],
                url=r["url"],
                branch=r.get("branch", "main"),
                description=r.get("description", ""),
                slug=r.get("slug", ""),
                changelog=changelog,
                review=review,
            )
        )

    yaml_settings = raw.get("settings", {})

    # Load Slack context config if available
    from open_agent_tag.services.slack.config import SlackContextSettings, load_slack_config

    slack_yaml = ROOT_DIR / "config" / "slack.yaml"
    slack_channels, slack_ctx_settings = load_slack_config(slack_yaml)

    return Settings(
        slack_bot_token=_require_env("SLACK_BOT_TOKEN"),
        slack_app_token=_require_env("SLACK_APP_TOKEN"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        confluence_base_url=_require_env("CONFLUENCE_BASE_URL"),
        confluence_email=_require_env("CONFLUENCE_EMAIL"),
        confluence_api_token=_require_env("CONFLUENCE_API_TOKEN"),
        figma_access_token=_require_env("FIGMA_ACCESS_TOKEN"),
        figma_team_id=_require_env("FIGMA_TEAM_ID"),
        github_app_id=os.getenv("GITHUB_APP_ID", ""),
        github_app_private_key=os.getenv("GITHUB_APP_PRIVATE_KEY", ""),
        github_app_installation_id=os.getenv("GITHUB_APP_INSTALLATION_ID", ""),
        github_app_webhook_secret=os.getenv("GITHUB_APP_WEBHOOK_SECRET", ""),
        nvidia_api_key=os.getenv("NVIDIA_NIM_API_KEY", ""),
        proxy_port=int(os.getenv("PROXY_PORT", "8082")),
        default_proxy_model=os.getenv("DEFAULT_PROXY_MODEL", DEFAULT_PROXY_MODEL),
        slack_user_token=os.getenv("SLACK_USER_TOKEN", ""),
        company_name=os.getenv("COMPANY_NAME", "Your company name"),
        repos=repos,
        slack_channels=slack_channels,
        slack_context_settings={
            "max_search_results": slack_ctx_settings.max_search_results,
            "max_thread_messages": slack_ctx_settings.max_thread_messages,
            "thread_summary_model": slack_ctx_settings.thread_summary_model,
            "max_image_bytes": slack_ctx_settings.max_image_bytes,
        },
        claude_model=yaml_settings.get("claude_model", DEFAULT_MODEL),
        claude_vision_model=yaml_settings.get("claude_vision_model", DEFAULT_VISION_MODEL),
        max_tool_rounds=yaml_settings.get("max_tool_rounds", 30),
        model_pricing=yaml_settings.get("model_pricing", {}),
        allowed_coding_usergroup_id=os.getenv("ALLOWED_CODING_USERGROUP_ID", ""),
        changelog_model=yaml_settings.get("changelog_model", DEFAULT_CHANGELOG_MODEL),
        changelog_triage_model=yaml_settings.get(
            "changelog_triage_model", DEFAULT_CHANGELOG_TRIAGE_MODEL
        ),
        changelog_max_tool_rounds=yaml_settings.get("changelog_max_tool_rounds", 15),
        confluence_changelog_parent_id=yaml_settings.get("confluence_changelog_parent_id", ""),
        sandbox_enabled=yaml_settings.get("sandbox_enabled", True),
        sandbox_excluded_commands=yaml_settings.get(
            "sandbox_excluded_commands",
            [
                "git",
                "mvn",
                "pnpm",
                "poetry",
                "buf",
                "java",
                "javac",
                "node",
                "npx",
                "pytest",
            ],
        ),
        lsp_plugin_dirs=yaml_settings.get("lsp_plugin_dirs", []),
        lsp_enabled=yaml_settings.get("lsp_enabled", True),
        jam_api_key=os.getenv("JAM_API_KEY", ""),
        grafana_url=os.getenv("GRAFANA_URL", ""),
        grafana_token=os.getenv("GRAFANA_TOKEN", ""),
        lucid_api_key=os.getenv("LUCID_API_KEY", ""),
        lucid_mcp_url=os.getenv("LUCID_MCP_URL", "https://mcp.lucid.app/mcp"),
        lucid_mcp_client_id=os.getenv("LUCID_MCP_CLIENT_ID", ""),
        lucid_mcp_client_secret=os.getenv("LUCID_MCP_CLIENT_SECRET", ""),
        lucid_mcp_refresh_token=os.getenv("LUCID_MCP_REFRESH_TOKEN", ""),
        bug_report_channel_id=os.getenv("BUG_REPORT_CHANNEL_ID", ""),
    )
