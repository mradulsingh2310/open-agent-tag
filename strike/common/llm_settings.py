"""Central LLM constants — single source of truth for all model identifiers."""

from __future__ import annotations

# ── Default models ────────────────────────────────────────────────────
DEFAULT_MODEL = "z-ai/glm5"
DEFAULT_VISION_MODEL = "claude-sonnet-4-5-20250929"
DEFAULT_CHANGELOG_MODEL = "claude-sonnet-4-5-20250929"
DEFAULT_CHANGELOG_TRIAGE_MODEL = "claude-sonnet-4-5-20250929"
DEFAULT_PROXY_MODEL = "z-ai/glm5"
DEFAULT_THREAD_SUMMARY_MODEL = "z-ai/glm5"

# ── User-facing aliases (used by --model flag) ────────────────────────
MODEL_ALIASES: dict[str, str] = {
    "opus": "claude-opus-4-6",
    "sonnet": "claude-sonnet-4-5-20250929",
    "haiku": "claude-haiku-4-5-20251001",
    "glm5": "z-ai/glm5",
}
