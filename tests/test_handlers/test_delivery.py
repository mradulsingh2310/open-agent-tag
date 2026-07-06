"""Tests for src/open_agent_tag/handlers/delivery.py - Response delivery.

Includes unit tests for LLM summary and Slack delivery tiers.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.handlers.delivery import (
    _SHORT_LIMIT,
    deliver_response,
)


class TestConstants:
    """Tests for delivery limits."""

    def test_short_limit(self):
        assert _SHORT_LIMIT == 4_000


class TestDeliverResponse:
    """Tests for deliver_response function."""

    @pytest.fixture
    def mock_client(self):
        client = MagicMock()
        client.chat_postMessage = AsyncMock(return_value={"ok": True})
        client.files_upload_v2 = AsyncMock(return_value={"ok": True})
        return client

    @pytest.mark.asyncio
    async def test_short_response_sent_inline(self, mock_client):
        answer = "Short answer under limit."

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        mock_client.chat_postMessage.assert_called_once()
        call_kwargs = mock_client.chat_postMessage.call_args[1]
        assert call_kwargs["text"] == answer
        mock_client.files_upload_v2.assert_not_called()

    @pytest.mark.asyncio
    async def test_long_response_no_config_sends_file_only(self, mock_client):
        """Without config/tracker the LLM path returns None; only the file is sent."""
        answer = "a" * 50_000

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        # No summary message, just the file upload
        mock_client.chat_postMessage.assert_not_called()
        mock_client.files_upload_v2.assert_called_once()

        file_kwargs = mock_client.files_upload_v2.call_args[1]
        assert file_kwargs["channel"] == "C12345"
        assert file_kwargs["filename"] == "response.md"

    @pytest.mark.asyncio
    async def test_long_response_uses_llm_summary(self, mock_client):
        """When config and cost_tracker are provided the LLM summary is posted."""
        mock_config = MagicMock()
        mock_config.anthropic_api_key = "test-key"
        mock_config.claude_model = "claude-haiku-4-5-20251001"
        mock_config.model_pricing = {}

        mock_tracker = MagicMock()
        mock_tracker._phase = "agent"

        answer = "a" * 50_000

        fake_response = MagicMock()
        fake_response.content = [MagicMock(text="This is an LLM summary.")]
        fake_response.usage = MagicMock(input_tokens=100, output_tokens=20)

        with patch("open_agent_tag.common.cost.TrackedAnthropic") as MockLLM:
            instance = MockLLM.return_value
            instance.messages = MagicMock()
            instance.messages.create = AsyncMock(return_value=fake_response)

            await deliver_response(
                mock_client,
                "C12345",
                "1234567890.123456",
                answer,
                config=mock_config,
                cost_tracker=mock_tracker,
            )

        mock_client.chat_postMessage.assert_called_once()
        summary_text = mock_client.chat_postMessage.call_args[1]["text"]
        assert "LLM summary" in summary_text
        assert "full response" in summary_text.lower()
        mock_client.files_upload_v2.assert_called_once()

    @pytest.mark.asyncio
    async def test_llm_failure_sends_file_without_summary(self, mock_client):
        """If the LLM call raises, we just send the file — no summary message."""
        mock_config = MagicMock()
        mock_config.anthropic_api_key = "test-key"
        mock_config.claude_model = "claude-haiku-4-5-20251001"
        mock_config.model_pricing = {}

        mock_tracker = MagicMock()
        mock_tracker._phase = "agent"

        answer = "First line\nSecond line\n" + "x" * 50_000

        with patch("open_agent_tag.common.cost.TrackedAnthropic") as MockLLM:
            instance = MockLLM.return_value
            instance.messages = MagicMock()
            instance.messages.create = AsyncMock(side_effect=RuntimeError("API error"))

            await deliver_response(
                mock_client,
                "C12345",
                "1234567890.123456",
                answer,
                config=mock_config,
                cost_tracker=mock_tracker,
            )

        # No summary message posted; only the file
        mock_client.chat_postMessage.assert_not_called()
        mock_client.files_upload_v2.assert_called_once()

    @pytest.mark.asyncio
    async def test_long_response_with_extra_blocks_sent_separately(self, mock_client):
        answer = "a" * 50_000
        extra_blocks = [{"type": "actions", "elements": []}]

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
            extra_blocks=extra_blocks,
        )

        # No summary (no config), but extra_blocks message + file upload
        assert mock_client.chat_postMessage.call_count == 1
        last_call = mock_client.chat_postMessage.call_args[1]
        assert "blocks" in last_call
        assert last_call["blocks"] == extra_blocks

    @pytest.mark.asyncio
    async def test_empty_response(self, mock_client):
        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            "",
        )

        mock_client.chat_postMessage.assert_called_once()

    @pytest.mark.asyncio
    async def test_over_short_limit_sends_file(self, mock_client):
        """Anything over _SHORT_LIMIT immediately goes to file upload."""
        answer = "Line 1\n\n## Section\n\n" + "a" * _SHORT_LIMIT

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        mock_client.files_upload_v2.assert_called_once()


class TestDeliverResponseEdgeCases:
    """Edge case tests for deliver_response."""

    @pytest.fixture
    def mock_client(self):
        client = MagicMock()
        client.chat_postMessage = AsyncMock(return_value={"ok": True})
        client.files_upload_v2 = AsyncMock(return_value={"ok": True})
        return client

    @pytest.mark.asyncio
    async def test_response_with_markdown(self, mock_client):
        answer = "# Heading\n\n**Bold** and *italic* and `code`\n\n- Item 1\n- Item 2"

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        call_kwargs = mock_client.chat_postMessage.call_args[1]
        # markdown_to_mrkdwn converts ## → *bold*, **x** → *x*
        assert (
            call_kwargs["text"]
            == "*Heading*\n\n*Bold* and *italic* and `code`\n\n- Item 1\n- Item 2"
        )

    @pytest.mark.asyncio
    async def test_response_with_code_blocks(self, mock_client):
        answer = "Here's some code:\n```python\ndef hello():\n    print('hello')\n```\nDone."

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        mock_client.chat_postMessage.assert_called()

    @pytest.mark.asyncio
    async def test_response_with_unicode(self, mock_client):
        answer = "Hello 世界! 🎉 Émojis and ünïcödë"

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        call_kwargs = mock_client.chat_postMessage.call_args[1]
        assert call_kwargs["text"] == answer

    @pytest.mark.asyncio
    async def test_response_exactly_at_limit(self, mock_client):
        answer = "a" * _SHORT_LIMIT

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        mock_client.chat_postMessage.assert_called_once()
        mock_client.files_upload_v2.assert_not_called()

    @pytest.mark.asyncio
    async def test_multiline_response_preserved(self, mock_client):
        answer = "Line 1\nLine 2\nLine 3\n\nParagraph 2\n\nParagraph 3"

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        call_kwargs = mock_client.chat_postMessage.call_args[1]
        assert "\n" in call_kwargs["text"]

    @pytest.mark.asyncio
    async def test_file_upload_with_initial_comment(self, mock_client):
        answer = "a" * 50_000

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        file_kwargs = mock_client.files_upload_v2.call_args[1]
        assert "initial_comment" in file_kwargs
        assert "Full response" in file_kwargs["initial_comment"]


class TestDeliverResponseIntegration:
    """Integration tests for delivery scenarios."""

    @pytest.fixture
    def mock_client(self):
        client = MagicMock()
        client.chat_postMessage = AsyncMock(return_value={"ok": True, "ts": "123.456"})
        client.files_upload_v2 = AsyncMock(return_value={"ok": True})
        return client

    @pytest.mark.asyncio
    async def test_typical_code_review_response(self, mock_client):
        answer = """## Code Review Summary

I've reviewed the changes in PR #142. Here are my findings:

### Positive aspects
- Well-structured code
- Good test coverage
- Clear documentation

### Suggestions for improvement
1. Consider extracting the logic into a separate function
2. Add type hints for better maintainability

### Specific comments
- `src/main.py:42`: This could be simplified
- `tests/test_main.py:15`: Missing edge case test

Overall, the PR looks good! Just a few minor suggestions.
"""

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        mock_client.chat_postMessage.assert_called_once()

    @pytest.mark.asyncio
    async def test_plan_mode_response_with_buttons(self, mock_client):
        answer = """## Implementation Plan

### Approach
1. Create new service module
2. Add database migrations
3. Implement API endpoints
4. Add tests

### Estimated effort
~2-3 hours of work

### Files to modify
- `src/services/new_service.py`
- `src/api/routes.py`
- `tests/test_new_service.py`
"""

        extra_blocks = [
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Proceed"},
                    },
                ],
            }
        ]

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
            extra_blocks=extra_blocks,
        )

        # Two messages: content + buttons
        assert mock_client.chat_postMessage.call_count == 2
        first_call = mock_client.chat_postMessage.call_args_list[0][1]
        # Text is converted from markdown to mrkdwn (## → *bold*, etc.)
        from open_agent_tag.common.formatting.slack import markdown_to_mrkdwn

        assert first_call["text"] == markdown_to_mrkdwn(answer)
        assert "blocks" not in first_call

        second_call = mock_client.chat_postMessage.call_args_list[1][1]
        assert "blocks" in second_call
        assert second_call["blocks"] == extra_blocks

    @pytest.mark.asyncio
    async def test_large_diff_response(self, mock_client):
        answer = (
            "## Diff Analysis\n\n```diff\n"
            + "\n".join([f"+ Added line {i}" for i in range(5000)])
            + "\n```\n"
        )

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        # Over _SHORT_LIMIT → file upload
        mock_client.files_upload_v2.assert_called_once()
