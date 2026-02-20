"""Tests for strike/handlers/agent_runner.py - Model routing functions.

Covers resolve_model(), _is_anthropic_model(), and _build_model_env()
for multi-model support.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from strike.common.flags import MessageFlags
from strike.handlers.agent_runner import (
    _MODEL_ALIASES,
    _build_model_env,
    _is_anthropic_model,
    resolve_model,
)


# ── Helpers ────────────────────────────────────────────────────────────


def _make_config(
    claude_model: str = "claude-haiku-4-5-20251001",
    proxy_port: int = 8082,
    anthropic_api_key: str = "sk-test-key",
) -> MagicMock:
    """Build a minimal mock Settings for model-routing tests."""
    config = MagicMock()
    config.claude_model = claude_model
    config.proxy_port = proxy_port
    config.anthropic_api_key = anthropic_api_key
    return config


# ── resolve_model ──────────────────────────────────────────────────────


class TestResolveModel:
    """Tests for resolve_model(flags, config)."""

    def test_alias_opus(self):
        flags = MessageFlags(model="opus")
        config = _make_config()
        assert resolve_model(flags, config) == "claude-opus-4-6"

    def test_alias_sonnet(self):
        flags = MessageFlags(model="sonnet")
        config = _make_config()
        assert resolve_model(flags, config) == "claude-sonnet-4-5-20250929"

    def test_alias_haiku(self):
        flags = MessageFlags(model="haiku")
        config = _make_config()
        assert resolve_model(flags, config) == "claude-haiku-4-5-20251001"

    def test_alias_glm5(self):
        flags = MessageFlags(model="glm5")
        config = _make_config()
        assert resolve_model(flags, config) == "z-ai/glm5"

    def test_passthrough_model_with_slash(self):
        """A model ID containing '/' is treated as a direct pass-through."""
        flags = MessageFlags(model="nvidia/llama-3.1-70b")
        config = _make_config()
        assert resolve_model(flags, config) == "nvidia/llama-3.1-70b"

    def test_passthrough_another_slash_model(self):
        flags = MessageFlags(model="z-ai/glm5")
        config = _make_config()
        assert resolve_model(flags, config) == "z-ai/glm5"

    def test_unknown_model_without_slash_falls_back_to_config(self):
        """A model string that is neither an alias nor contains '/' falls back."""
        flags = MessageFlags(model="unknown-model")
        config = _make_config(claude_model="claude-sonnet-4-5-20250929")
        assert resolve_model(flags, config) == "claude-sonnet-4-5-20250929"

    def test_no_model_flag_returns_config_default(self):
        """When flags.model is None, the config default is returned."""
        flags = MessageFlags()
        config = _make_config(claude_model="claude-opus-4-6")
        assert resolve_model(flags, config) == "claude-opus-4-6"

    def test_empty_model_flag_returns_config_default(self):
        """An empty string model flag (falsy) returns the config default."""
        flags = MessageFlags(model="")
        config = _make_config(claude_model="claude-haiku-4-5-20251001")
        # Empty string is falsy, so flags.model evaluates to False
        assert resolve_model(flags, config) == "claude-haiku-4-5-20251001"

    def test_all_aliases_are_covered(self):
        """Sanity check: every key in _MODEL_ALIASES resolves correctly."""
        config = _make_config()
        for alias, expected_model in _MODEL_ALIASES.items():
            flags = MessageFlags(model=alias)
            assert resolve_model(flags, config) == expected_model


# ── _is_anthropic_model ────────────────────────────────────────────────


class TestIsAnthropicModel:
    """Tests for _is_anthropic_model(model)."""

    def test_claude_opus(self):
        assert _is_anthropic_model("claude-opus-4-6") is True

    def test_claude_sonnet(self):
        assert _is_anthropic_model("claude-sonnet-4-5-20250929") is True

    def test_claude_haiku(self):
        assert _is_anthropic_model("claude-haiku-4-5-20251001") is True

    def test_claude_prefix_generic(self):
        assert _is_anthropic_model("claude-anything") is True

    def test_nvidia_model(self):
        assert _is_anthropic_model("z-ai/glm5") is False

    def test_llama_model(self):
        assert _is_anthropic_model("nvidia/llama-3.1-70b") is False

    def test_empty_string(self):
        assert _is_anthropic_model("") is False

    def test_claude_not_prefix(self):
        """A string containing 'claude' but not as a prefix is not Anthropic."""
        assert _is_anthropic_model("not-claude-model") is False

    def test_claude_uppercase_not_matched(self):
        """The check is case-sensitive; 'Claude-' does not match."""
        assert _is_anthropic_model("Claude-opus-4-6") is False


# ── _build_model_env ───────────────────────────────────────────────────


class TestBuildModelEnv:
    """Tests for _build_model_env(model, config)."""

    def test_anthropic_model_returns_empty_env(self):
        config = _make_config(proxy_port=9090)
        env = _build_model_env("claude-sonnet-4-5-20250929", config)
        assert env == {}

    def test_anthropic_haiku_returns_empty_env(self):
        config = _make_config()
        env = _build_model_env("claude-haiku-4-5-20251001", config)
        assert env == {}

    def test_non_anthropic_sets_base_url_to_proxy(self):
        config = _make_config(proxy_port=8082)
        env = _build_model_env("z-ai/glm5", config)
        assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:8082"

    def test_non_anthropic_sets_auth_token(self):
        config = _make_config()
        env = _build_model_env("z-ai/glm5", config)
        assert env["ANTHROPIC_AUTH_TOKEN"] == "strike-proxy"

    def test_non_anthropic_overrides_all_model_tiers(self):
        config = _make_config()
        env = _build_model_env("nvidia/llama-3.1-70b", config)
        assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "nvidia/llama-3.1-70b"
        assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "nvidia/llama-3.1-70b"
        assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "nvidia/llama-3.1-70b"

    def test_non_anthropic_uses_config_proxy_port(self):
        config = _make_config(proxy_port=9999)
        env = _build_model_env("z-ai/glm5", config)
        assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:9999"

    def test_non_anthropic_env_has_exactly_five_keys(self):
        config = _make_config()
        env = _build_model_env("z-ai/glm5", config)
        expected_keys = {
            "ANTHROPIC_BASE_URL",
            "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL",
            "ANTHROPIC_DEFAULT_SONNET_MODEL",
            "ANTHROPIC_DEFAULT_OPUS_MODEL",
        }
        assert set(env.keys()) == expected_keys
