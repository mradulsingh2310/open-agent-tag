"""Tests for the retry decorator."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from open_agent_tag.common.retry import RateLimitError, retry

# ── Async tests ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_async_succeeds_first_try():
    call_count = 0

    @retry(max_retries=3)
    async def ok():
        nonlocal call_count
        call_count += 1
        return "done"

    assert await ok() == "done"
    assert call_count == 1


@pytest.mark.asyncio
async def test_async_retries_then_succeeds():
    call_count = 0

    @retry(max_retries=3)
    async def flaky():
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            raise ConnectionError("boom")
        return "recovered"

    with patch("open_agent_tag.common.retry.decorator.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        result = await flaky()

    assert result == "recovered"
    assert call_count == 3
    assert mock_sleep.await_count == 2


@pytest.mark.asyncio
async def test_async_exhausts_retries():
    @retry(max_retries=2)
    async def always_fail():
        raise RuntimeError("permanent")

    with patch("open_agent_tag.common.retry.decorator.asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(RuntimeError, match="permanent"):
            await always_fail()


@pytest.mark.asyncio
async def test_async_exclude_list():
    """Excluded exceptions should propagate immediately without retrying."""
    call_count = 0

    @retry(max_retries=3, exclude=[ValueError])
    async def bad_input():
        nonlocal call_count
        call_count += 1
        raise ValueError("nope")

    with pytest.raises(ValueError, match="nope"):
        await bad_input()

    assert call_count == 1  # no retries


@pytest.mark.asyncio
async def test_async_rate_limit_uses_retry_after():
    call_count = 0

    @retry(max_retries=2)
    async def rate_limited():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise RateLimitError("slow down", retry_after=7.5)
        return "ok"

    with patch("open_agent_tag.common.retry.decorator.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        result = await rate_limited()

    assert result == "ok"
    mock_sleep.assert_awaited_once_with(7.5)


# ── Sync tests ───────────────────────────────────────────────────────


def test_sync_succeeds_first_try():
    call_count = 0

    @retry(max_retries=3)
    def ok():
        nonlocal call_count
        call_count += 1
        return "done"

    assert ok() == "done"
    assert call_count == 1


def test_sync_retries_then_succeeds():
    call_count = 0

    @retry(max_retries=3)
    def flaky():
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            raise ConnectionError("boom")
        return "recovered"

    with patch("open_agent_tag.common.retry.decorator.time.sleep") as mock_sleep:
        result = flaky()

    assert result == "recovered"
    assert call_count == 3
    assert mock_sleep.call_count == 2


def test_sync_exhausts_retries():
    @retry(max_retries=2)
    def always_fail():
        raise RuntimeError("permanent")

    with patch("open_agent_tag.common.retry.decorator.time.sleep"):
        with pytest.raises(RuntimeError, match="permanent"):
            always_fail()


def test_sync_exclude_list():
    call_count = 0

    @retry(max_retries=3, exclude=[ValueError])
    def bad():
        nonlocal call_count
        call_count += 1
        raise ValueError("nope")

    with pytest.raises(ValueError):
        bad()

    assert call_count == 1


# ── Edge cases ───────────────────────────────────────────────────────


def test_functools_wraps_preserved():
    @retry(max_retries=1)
    def my_function():
        """My docstring."""
        pass

    assert my_function.__name__ == "my_function"
    assert my_function.__doc__ == "My docstring."


@pytest.mark.asyncio
async def test_async_functools_wraps_preserved():
    @retry(max_retries=1)
    async def my_async_function():
        """Async docstring."""
        pass

    assert my_async_function.__name__ == "my_async_function"
    assert my_async_function.__doc__ == "Async docstring."


def test_max_retries_zero():
    """With max_retries=0, the function is called once and failures raise immediately."""
    call_count = 0

    @retry(max_retries=0)
    def no_retry():
        nonlocal call_count
        call_count += 1
        raise RuntimeError("fail")

    with pytest.raises(RuntimeError, match="fail"):
        no_retry()

    assert call_count == 1


@pytest.mark.asyncio
async def test_async_backoff_delays():
    """Verify exponential backoff: 2^0=1, 2^1=2."""
    call_count = 0

    @retry(max_retries=2, backoff_base=2.0)
    async def always_fail():
        nonlocal call_count
        call_count += 1
        raise ConnectionError("down")

    with patch("open_agent_tag.common.retry.decorator.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        with pytest.raises(ConnectionError):
            await always_fail()

    assert mock_sleep.await_count == 2
    mock_sleep.assert_any_await(1.0)  # 2^0
    mock_sleep.assert_any_await(2.0)  # 2^1
