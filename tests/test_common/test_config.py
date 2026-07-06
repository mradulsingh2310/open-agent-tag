"""Tests for src/open_agent_tag/common/config/settings.py - Settings defaults.

Covers default values for NVIDIA NIM proxy-related settings.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from open_agent_tag.common.config import Settings


def _make_minimal_settings(**overrides) -> Settings:
    """Build a Settings instance with required fields stubbed out.

    All required (no-default) string fields are given placeholder values
    so we can test default behaviour of optional fields.
    """
    defaults = dict(
        slack_bot_token="xoxb-test",
        slack_app_token="xapp-test",
        anthropic_api_key="sk-test",
        confluence_base_url="https://test.atlassian.net/wiki",
        confluence_email="test@test.com",
        confluence_api_token="ct-test",
        figma_access_token="fig-test",
        figma_team_id="team-123",
    )
    defaults.update(overrides)
    return Settings(**defaults)


class TestSettingsDefaults:
    """Tests for default values on Settings fields."""

    def test_nvidia_api_key_defaults_to_empty_string(self):
        settings = _make_minimal_settings()
        assert settings.nvidia_api_key == ""

    def test_proxy_port_defaults_to_8082(self):
        settings = _make_minimal_settings()
        assert settings.proxy_port == 8082

    def test_default_proxy_model(self):
        settings = _make_minimal_settings()
        assert settings.default_proxy_model == "moonshotai/kimi-k2.5"

    def test_nvidia_api_key_can_be_overridden(self):
        settings = _make_minimal_settings(nvidia_api_key="nvapi-test-key")
        assert settings.nvidia_api_key == "nvapi-test-key"

    def test_proxy_port_can_be_overridden(self):
        settings = _make_minimal_settings(proxy_port=9090)
        assert settings.proxy_port == 9090

    def test_default_proxy_model_can_be_overridden(self):
        settings = _make_minimal_settings(default_proxy_model="nvidia/llama-3.1-70b")
        assert settings.default_proxy_model == "nvidia/llama-3.1-70b"

    def test_claude_model_default(self):
        settings = _make_minimal_settings()
        assert settings.claude_model == "claude-haiku-4-5-20251001"

    def test_sandbox_enabled_default(self):
        settings = _make_minimal_settings()
        assert settings.sandbox_enabled is True

    def test_jam_api_key_defaults_to_empty(self):
        settings = _make_minimal_settings()
        assert settings.jam_api_key == ""

    def test_grafana_url_defaults_to_empty(self):
        settings = _make_minimal_settings()
        assert settings.grafana_url == ""

    def test_grafana_token_defaults_to_empty(self):
        settings = _make_minimal_settings()
        assert settings.grafana_token == ""

    def test_bug_report_channel_id_defaults_to_empty(self):
        settings = _make_minimal_settings()
        assert settings.bug_report_channel_id == ""

    def test_jam_api_key_can_be_overridden(self):
        settings = _make_minimal_settings(jam_api_key="jam-key-123")
        assert settings.jam_api_key == "jam-key-123"

    def test_bug_report_channel_id_can_be_overridden(self):
        settings = _make_minimal_settings(bug_report_channel_id="C12345")
        assert settings.bug_report_channel_id == "C12345"
