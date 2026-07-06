"""Unit tests for TitleGenerator — mocked Anthropic client."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.services.title_generator import TitleGenerator

pytestmark = pytest.mark.asyncio


@pytest.fixture
def mock_anthropic():
    """Patch the Anthropic client constructor."""
    with patch("open_agent_tag.services.title_generator.anthropic.AsyncAnthropic") as mock_cls:
        client = AsyncMock()
        mock_cls.return_value = client
        yield client


@pytest.fixture
def generator(mock_anthropic) -> TitleGenerator:
    return TitleGenerator(api_key="test-key", model="claude-haiku-4-5-20251001")


def _make_response(text: str):
    """Build a minimal Anthropic response mock."""
    content_block = MagicMock()
    content_block.text = text
    response = MagicMock()
    response.content = [content_block]
    return response


class TestTitleGeneration:
    async def test_generates_title(self, generator, mock_anthropic):
        mock_anthropic.messages.create = AsyncMock(
            return_value=_make_response("Database Migration Strategy")
        )

        title = await generator.generate(
            user_message="How should we migrate our PostgreSQL database?",
            assistant_response="Here's a strategy for migrating your database...",
        )

        assert title == "Database Migration Strategy"
        mock_anthropic.messages.create.assert_called_once()

    async def test_strips_quotes_from_title(self, generator, mock_anthropic):
        mock_anthropic.messages.create = AsyncMock(
            return_value=_make_response('"API Error Handling"')
        )

        title = await generator.generate(
            user_message="How do I handle errors?",
            assistant_response="Error handling...",
        )

        assert title == "API Error Handling"

    async def test_fallback_on_empty_response(self, generator, mock_anthropic):
        mock_anthropic.messages.create = AsyncMock(return_value=_make_response(""))

        title = await generator.generate(
            user_message="What is the meaning of life?",
            assistant_response="42...",
        )

        assert title == "What is the meaning of life?"

    async def test_fallback_on_exception(self, generator, mock_anthropic):
        mock_anthropic.messages.create = AsyncMock(side_effect=Exception("API error"))

        title = await generator.generate(
            user_message="A longer message that exceeds fifty characters easily for testing",
            assistant_response="some response",
        )

        assert title == "A longer message that exceeds fifty characters ea..."

    async def test_fallback_on_timeout(self, generator, mock_anthropic):
        async def slow_call(**kwargs):
            await asyncio.sleep(10)

        mock_anthropic.messages.create = AsyncMock(side_effect=slow_call)

        title = await generator.generate(
            user_message="Quick question",
            assistant_response="Quick answer",
        )

        assert title == "Quick question"

    async def test_truncates_long_title(self, generator, mock_anthropic):
        long_title = "A" * 150
        mock_anthropic.messages.create = AsyncMock(return_value=_make_response(long_title))

        title = await generator.generate(
            user_message="test",
            assistant_response="test",
        )

        assert len(title) == 100

    async def test_model_passed_to_api(self, generator, mock_anthropic):
        mock_anthropic.messages.create = AsyncMock(return_value=_make_response("Title"))

        await generator.generate(
            user_message="test",
            assistant_response="test",
        )

        call_kwargs = mock_anthropic.messages.create.call_args[1]
        assert call_kwargs["model"] == "claude-haiku-4-5-20251001"
        assert call_kwargs["max_tokens"] == 30
