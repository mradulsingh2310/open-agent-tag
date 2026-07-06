"""Central LLM constants — single source of truth for all model identifiers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# ── Default models ────────────────────────────────────────────────────
DEFAULT_MODEL = "claude-haiku-4-5-20251001"
DEFAULT_VISION_MODEL = "claude-sonnet-4-6"
DEFAULT_CHANGELOG_MODEL = "claude-sonnet-4-6"
DEFAULT_CHANGELOG_TRIAGE_MODEL = "claude-haiku-4-5-20251001"
DEFAULT_THREAD_SUMMARY_MODEL = "claude-haiku-4-5-20251001"

# ── Proxy tier models — per-tier routing through the embedded proxy ────
DEFAULT_PROXY_HAIKU_MODEL = "moonshotai/kimi-k2.5"
DEFAULT_PROXY_SONNET_MODEL = "moonshotai/kimi-k2.5"
DEFAULT_PROXY_OPUS_MODEL = "moonshotai/kimi-k2.5"

# Legacy alias kept for backward compatibility
DEFAULT_PROXY_MODEL = DEFAULT_PROXY_SONNET_MODEL

# ── User-facing aliases (used by --model flag) ────────────────────────
MODEL_ALIASES: dict[str, str] = {
    "opus": "claude-opus-4-6",
    "sonnet": "claude-sonnet-4-6",
    "haiku": "claude-haiku-4-5-20251001",
    "kimi-k2.5": "moonshotai/kimi-k2.5",
}

# ── Context window sizes (tokens) ────────────────────────────────────
MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    "claude-opus-4-6": 200_000,
    "claude-sonnet-4-6": 200_000,
    "claude-haiku-4-5-20251001": 200_000,
}
DEFAULT_CONTEXT_WINDOW = 200_000


def get_context_window_size(model: str) -> int:
    """Return the context window size for *model*, falling back to default."""
    return MODEL_CONTEXT_WINDOWS.get(model, DEFAULT_CONTEXT_WINDOW)


def is_anthropic_model(model: str) -> bool:
    """Check if a model is a native Anthropic model."""
    return model.startswith("claude-")


class ThinkingBudget(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass
class ModelInfo:
    """Metadata for a single available model."""

    id: str
    name: str
    provider: str
    description: str
    supports_thinking: bool = True
    max_tokens: int = 200_000
    is_default: bool = False


AVAILABLE_MODELS: list[ModelInfo] = [
    ModelInfo(
        id="claude-sonnet-4-6",
        name="Sonnet 4.6",
        provider="Anthropic",
        description="Most efficient for everyday tasks",
        supports_thinking=True,
        max_tokens=200_000,
        is_default=True,
    ),
    ModelInfo(
        id="claude-opus-4-6",
        name="Opus 4.6",
        provider="Anthropic",
        description="Most powerful for complex tasks",
        supports_thinking=True,
        max_tokens=200_000,
    ),
    ModelInfo(
        id="claude-haiku-4-5-20251001",
        name="Haiku 4.5",
        provider="Anthropic",
        description="Fastest responses, great for simple tasks",
        supports_thinking=True,
        max_tokens=200_000,
    ),
    ModelInfo(
        id="moonshotai/kimi-k2.5",
        name="Kimi K2.5",
        provider="Moonshot AI",
        description="Open-source alternative via proxy",
        supports_thinking=True,
        max_tokens=131_072,
    ),
]

DEFAULT_WEB_MODEL = "claude-sonnet-4-6"


def build_model_env(model: str, proxy_port: int) -> dict[str, str]:
    """Build env vars to route a non-Anthropic model through the embedded proxy.

    When the user explicitly selects a single model (e.g. via --model flag),
    all Claude tiers are routed to that one model.
    """
    env: dict[str, str] = {}
    if not is_anthropic_model(model):
        env["ANTHROPIC_BASE_URL"] = f"http://127.0.0.1:{proxy_port}"
        env["ANTHROPIC_AUTH_TOKEN"] = "open-agent-tag-proxy"
        env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = model
        env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = model
        env["ANTHROPIC_DEFAULT_OPUS_MODEL"] = model
    return env
