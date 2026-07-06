"""Configuration management for Open Agent Tag application."""

from open_agent_tag.common.config.settings import (
    DATA_DIR,
    REPOS_DIR,
    ROOT_DIR,
    ChangelogAppConfig,
    ChangelogConfig,
    OpenAgentTagSettings,
    RepoConfig,
    Settings,
    load_config,
    open_agent_tag_settings,
)

__all__ = [
    "Settings",
    "OpenAgentTagSettings",
    "open_agent_tag_settings",
    "RepoConfig",
    "ChangelogConfig",
    "ChangelogAppConfig",
    "load_config",
    "ROOT_DIR",
    "DATA_DIR",
    "REPOS_DIR",
]
