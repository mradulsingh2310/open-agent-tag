"""Dependency injection for FastAPI."""

from fastapi import HTTPException
import logging

logger = logging.getLogger(__name__)

from strike.proxy.config.settings import NVIDIA_NIM_BASE_URL, Settings
from strike.proxy.config.settings import get_settings as _get_settings
from strike.proxy.providers.base import BaseProvider, ProviderConfig

# Global provider instance (singleton)
_provider: BaseProvider | None = None


def get_settings() -> Settings:
    """Get application settings via dependency injection."""
    return _get_settings()


def get_provider() -> BaseProvider:
    """Get or create the provider instance based on settings.provider_type."""
    global _provider
    if _provider is None:
        settings = get_settings()

        if settings.provider_type == "nvidia_nim":
            if (
                not settings.nvidia_nim_api_key
                or not settings.nvidia_nim_api_key.strip()
            ):
                raise HTTPException(
                    status_code=503,
                    detail=(
                        "NVIDIA_NIM_API_KEY is not set. Add it to your .env file. "
                        "Get a key at https://build.nvidia.com/settings/api-keys"
                    ),
                )
            from strike.proxy.providers.nvidia_nim import NvidiaNimProvider

            config = ProviderConfig(
                api_key=settings.nvidia_nim_api_key,
                base_url=NVIDIA_NIM_BASE_URL,
                rate_limit=settings.provider_rate_limit,
                rate_window=settings.provider_rate_window,
                http_read_timeout=settings.http_read_timeout,
                http_write_timeout=settings.http_write_timeout,
                http_connect_timeout=settings.http_connect_timeout,
            )
            _provider = NvidiaNimProvider(config, nim_settings=settings.nim)
            logger.info("Provider initialized: %s", settings.provider_type)
        else:
            raise ValueError(
                f"Unsupported provider_type: '{settings.provider_type}'. "
                f"Supported: 'nvidia_nim'"
            )
    return _provider


async def cleanup_provider():
    """Cleanup provider resources."""
    global _provider
    if _provider:
        client = getattr(_provider, "_client", None)
        if client and hasattr(client, "aclose"):
            await client.aclose()
    _provider = None
    logger.debug("Provider cleanup completed")
