"""Slack context config — dataclasses and YAML loader."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from strike.common.llm_settings import DEFAULT_THREAD_SUMMARY_MODEL


@dataclass
class SlackChannelConfig:
    id: str
    name: str
    description: str
    keywords: list[str] = field(default_factory=list)


@dataclass
class SlackContextSettings:
    max_search_results: int = 20
    max_thread_messages: int = 50
    thread_summary_model: str = DEFAULT_THREAD_SUMMARY_MODEL
    max_image_bytes: int = 5 * 1024 * 1024


def load_slack_config(
    path: Path,
) -> tuple[list[SlackChannelConfig], SlackContextSettings]:
    """Load channel registry and settings from slack.yaml."""
    if not path.exists():
        return [], SlackContextSettings()

    with open(path) as f:
        raw = yaml.safe_load(f) or {}

    channels = [
        SlackChannelConfig(
            id=ch["id"],
            name=ch["name"],
            description=ch.get("description", ""),
            keywords=ch.get("keywords", []),
        )
        for ch in raw.get("channels", [])
        if "id" in ch and "name" in ch
    ]

    raw_settings = raw.get("settings", {})
    settings = SlackContextSettings(
        max_search_results=raw_settings.get("max_search_results", 20),
        max_thread_messages=raw_settings.get("max_thread_messages", 50),
        thread_summary_model=raw_settings.get(
            "thread_summary_model", DEFAULT_THREAD_SUMMARY_MODEL
        ),
        max_image_bytes=raw_settings.get("max_image_bytes", 5 * 1024 * 1024),
    )

    return channels, settings
