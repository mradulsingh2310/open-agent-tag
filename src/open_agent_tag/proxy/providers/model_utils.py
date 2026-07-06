"""Model name normalization utilities.

Centralizes model name mapping logic to avoid duplication across the codebase.
"""

from open_agent_tag.common.llm_settings import (
    DEFAULT_PROXY_HAIKU_MODEL,
    DEFAULT_PROXY_OPUS_MODEL,
    DEFAULT_PROXY_SONNET_MODEL,
)

# Provider prefixes to strip from model names
_PROVIDER_PREFIXES = ["anthropic/", "openai/", "gemini/"]

# Claude model identifiers
_CLAUDE_IDENTIFIERS = ["haiku", "sonnet", "opus", "claude"]


def strip_provider_prefixes(model: str) -> str:
    """
    Strip provider prefixes from model name.

    Args:
        model: The model name, possibly with prefix

    Returns:
        Model name without provider prefix
    """
    for prefix in _PROVIDER_PREFIXES:
        if model.startswith(prefix):
            return model[len(prefix) :]
    return model


def is_claude_model(model: str) -> bool:
    """
    Check if a model name identifies as a Claude model.

    Args:
        model: The (prefix-stripped) model name

    Returns:
        True if this is a Claude model
    """
    model_lower = model.lower()
    return any(name in model_lower for name in _CLAUDE_IDENTIFIERS)


def normalize_model_name(
    model: str,
    haiku_model: str | None = None,
    sonnet_model: str | None = None,
    opus_model: str | None = None,
) -> str:
    """
    Normalize a model name by stripping prefixes and mapping to the appropriate
    tier model.

    Claude haiku requests map to haiku_model, opus to opus_model, and all other
    Claude models (sonnet, generic claude-*) to sonnet_model. Non-Claude models
    are returned unchanged.

    Args:
        model: The model name (may include provider prefix)
        haiku_model: Target model for haiku-tier requests. Falls back to
                     DEFAULT_PROXY_HAIKU_MODEL.
        sonnet_model: Target model for sonnet-tier requests. Falls back to
                      DEFAULT_PROXY_SONNET_MODEL.
        opus_model: Target model for opus-tier requests. Falls back to
                    DEFAULT_PROXY_OPUS_MODEL.

    Returns:
        Normalized model name
    """
    clean = strip_provider_prefixes(model)

    if not is_claude_model(clean):
        return model

    model_lower = clean.lower()
    if "haiku" in model_lower:
        return haiku_model or DEFAULT_PROXY_HAIKU_MODEL
    if "opus" in model_lower:
        return opus_model or DEFAULT_PROXY_OPUS_MODEL
    return sonnet_model or DEFAULT_PROXY_SONNET_MODEL


def get_original_model(model: str) -> str:
    """
    Get the original model name, storing it before normalization.

    Convenience function that returns the input unchanged, intended to be
    called alongside normalize_model_name to capture the original.

    Args:
        model: The model name

    Returns:
        The model name unchanged (for documentation purposes)
    """
    return model
