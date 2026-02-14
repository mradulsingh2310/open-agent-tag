"""Reusable retry decorator with exponential backoff and rate-limit awareness."""

from __future__ import annotations

import asyncio
import functools
import logging
import time
from typing import Any, Callable

log = logging.getLogger("strike.retry")


class RateLimitError(Exception):
    """Raised when an HTTP 429 is received. Carries the server's retry-after hint."""

    def __init__(
        self, message: str = "Rate limited", retry_after: float | None = None
    ) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def retry(
    max_retries: int = 3,
    backoff_base: float = 2.0,
    exclude: list[type[BaseException]] | None = None,
    soft_fail: bool = False,
) -> Callable:
    """Decorator that retries on failure with exponential backoff.

    - Auto-detects sync vs async callables.
    - Retries on all exceptions except those in *exclude*.
    - For ``RateLimitError`` the decorator sleeps for ``retry_after`` seconds
      (if provided) instead of using exponential backoff.
    - If ``soft_fail=True``, returns an error string instead of raising after all retries exhausted.
    """
    excluded = tuple(exclude) if exclude else ()

    def decorator(fn: Callable) -> Callable:
        if asyncio.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                last_exc: BaseException | None = None
                for attempt in range(max_retries + 1):
                    try:
                        return await fn(*args, **kwargs)
                    except excluded:
                        raise
                    except Exception as exc:
                        last_exc = exc
                        if attempt < max_retries:
                            delay = _pick_delay(exc, attempt, backoff_base)
                            log.warning(
                                "Retry %d/%d for %s after %s — sleeping %.1fs",
                                attempt + 1,
                                max_retries,
                                fn.__name__,
                                exc,
                                delay,
                            )
                            await asyncio.sleep(delay)
                if soft_fail:
                    return f"Error after {max_retries} retries: {last_exc}"
                raise last_exc  # type: ignore[misc]

            return async_wrapper
        else:

            @functools.wraps(fn)
            def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
                last_exc: BaseException | None = None
                for attempt in range(max_retries + 1):
                    try:
                        return fn(*args, **kwargs)
                    except excluded:
                        raise
                    except Exception as exc:
                        last_exc = exc
                        if attempt < max_retries:
                            delay = _pick_delay(exc, attempt, backoff_base)
                            log.warning(
                                "Retry %d/%d for %s after %s — sleeping %.1fs",
                                attempt + 1,
                                max_retries,
                                fn.__name__,
                                exc,
                                delay,
                            )
                            time.sleep(delay)
                if soft_fail:
                    return f"Error after {max_retries} retries: {last_exc}"
                raise last_exc  # type: ignore[misc]

            return sync_wrapper

    return decorator


def _pick_delay(exc: Exception, attempt: int, backoff_base: float) -> float:
    """Return the delay before the next retry attempt."""
    if isinstance(exc, RateLimitError) and exc.retry_after is not None:
        return exc.retry_after
    return backoff_base**attempt
