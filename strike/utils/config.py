"""Load environment variables and parse repos.yaml into typed config."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "data"
REPOS_DIR = ROOT_DIR / "repos"


@dataclass
class RepoConfig:
    name: str
    url: str
    branch: str
    description: str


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

    # GitHub
    github_token: str = ""

    # Company
    company_name: str = "Your company name"

    # Repos
    repos: list[RepoConfig] = field(default_factory=list)

    # Agent settings
    claude_model: str = "claude-haiku-4-5-20251001"
    claude_vision_model: str = "claude-sonnet-4-5-20250929"
    max_tool_rounds: int = 30
    sync_interval_seconds: int = 900
    stale_threshold_seconds: int = 300

    # Figma
    figma_project_ids: list[str] = field(default_factory=list)

    # Model pricing (USD per million tokens) — used for OTel cost metrics
    model_pricing: dict[str, dict[str, float]] = field(default_factory=dict)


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

    repos = [
        RepoConfig(
            name=r["name"],
            url=r["url"],
            branch=r.get("branch", "main"),
            description=r.get("description", ""),
        )
        for r in raw.get("repos", [])
    ]

    yaml_settings = raw.get("settings", {})
    figma_cfg = raw.get("figma", {})

    return Settings(
        slack_bot_token=_require_env("SLACK_BOT_TOKEN"),
        slack_app_token=_require_env("SLACK_APP_TOKEN"),
        anthropic_api_key=_require_env("ANTHROPIC_API_KEY"),
        confluence_base_url=_require_env("CONFLUENCE_BASE_URL"),
        confluence_email=_require_env("CONFLUENCE_EMAIL"),
        confluence_api_token=_require_env("CONFLUENCE_API_TOKEN"),
        figma_access_token=_require_env("FIGMA_ACCESS_TOKEN"),
        figma_team_id=_require_env("FIGMA_TEAM_ID"),
        github_token=os.getenv("GITHUB_TOKEN", ""),
        company_name=os.getenv("COMPANY_NAME", "Your company name"),
        repos=repos,
        claude_model=yaml_settings.get("claude_model", "claude-haiku-4-5-20251001"),
        claude_vision_model=yaml_settings.get("claude_vision_model", "claude-sonnet-4-5-20250929"),
        max_tool_rounds=yaml_settings.get("max_tool_rounds", 30),
        sync_interval_seconds=yaml_settings.get("sync_interval_seconds", 900),
        stale_threshold_seconds=yaml_settings.get("stale_threshold_seconds", 300),
        figma_project_ids=figma_cfg.get("project_ids", []),
        model_pricing=yaml_settings.get("model_pricing", {}),
    )
