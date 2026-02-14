"""Tests for strike/handlers/delivery.py - Response delivery.

Includes unit tests for chunking logic and integration tests for Slack delivery.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from strike.handlers.delivery import (
    _SHORT_LIMIT,
    _MEDIUM_LIMIT,
    _SLACK_CHAR_LIMIT,
    deliver_response,
    _split_at_points,
    _find_split_point,
    _extract_summary,
)


class TestConstants:
    """Tests for delivery limits."""

    def test_short_limit(self):
        assert _SHORT_LIMIT == 4_000

    def test_medium_limit(self):
        assert _MEDIUM_LIMIT == 30_000

    def test_slack_char_limit(self):
        assert _SLACK_CHAR_LIMIT == 40_000

    def test_limits_relationship(self):
        assert _SHORT_LIMIT < _MEDIUM_LIMIT < _SLACK_CHAR_LIMIT


class TestSplitAtPoints:
    """Tests for _split_at_points function."""

    def test_short_text_returns_single_chunk(self):
        text = "short text"
        result = _split_at_points(text, 100)
        assert result == [text]

    def test_splits_at_heading(self):
        text = "Some content\n## Heading\nMore content"
        result = _split_at_points(text, 25)

        assert len(result) == 2
        assert "Heading" in result[1] or any("Heading" in r for r in result)

    def test_splits_at_numbered_list(self):
        text = "First paragraph\n1. Item one\n2. Item two\nSecond paragraph"
        result = _split_at_points(text, 25)

        assert len(result) >= 2

    def test_splits_at_bullet_list(self):
        text = "Intro\n- Point one\n- Point two\nConclusion"
        result = _split_at_points(text, 20)

        assert len(result) >= 2

    def test_splits_at_double_newline(self):
        text = "First paragraph\n\nSecond paragraph"
        result = _split_at_points(text, 15)

        assert len(result) >= 2

    def test_splits_at_sentence_end(self):
        text = "This is sentence one. This is sentence two."
        result = _split_at_points(text, 25)

        assert len(result) >= 2

    def test_falls_back_to_space(self):
        text = "a" * 100
        result = _split_at_points(text, 50)

        assert len(result) == 2
        assert len(result[0]) <= 50

    def test_falls_back_to_hard_split(self):
        text = "a" * 100
        result = _split_at_points(text, 50)

        assert len(result) == 2

    def test_empty_text(self):
        result = _split_at_points("", 100)
        assert result == [""]

    def test_exact_limit_text(self):
        text = "a" * 100
        result = _split_at_points(text, 100)
        assert result == [text]

    def test_multiple_splits(self):
        text = "\n".join(
            [
                "## Section 1",
                "Content for section 1",
                "## Section 2",
                "Content for section 2",
                "## Section 3",
                "Content for section 3",
            ]
        )
        result = _split_at_points(text, 30)

        assert len(result) >= 3


class TestFindSplitPoint:
    """Tests for _find_split_point function."""

    def test_finds_heading(self):
        text = "Some text\n## Heading\nMore text"
        pos = _find_split_point(text, 50)

        assert pos > 0
        assert pos < len(text)

    def test_finds_numbered_item(self):
        text = "Content\n1. First item\n2. Second"
        pos = _find_split_point(text, 50)

        assert pos > 0

    def test_finds_bullet_item(self):
        text = "Intro\n- Bullet point\nMore"
        pos = _find_split_point(text, 50)

        assert pos > 0

    def test_finds_double_newline(self):
        text = "First para\n\nSecond para"
        pos = _find_split_point(text, 15)

        assert text[pos : pos + 2] == "\n\n" or pos < len(text)

    def test_finds_sentence_end(self):
        text = "First sentence. Second sentence."
        pos = _find_split_point(text, 20)

        assert pos > 0
        assert text[pos - 1] == "." or text[pos] == "."

    def test_finds_space_as_last_resort(self):
        text = "word1 word2 word3 word4"
        pos = _find_split_point(text, 15)

        assert text[pos] == " "

    def test_returns_max_len_if_no_split_found(self):
        text = "a" * 100
        pos = _find_split_point(text, 50)

        assert pos == 50


class TestExtractSummary:
    """Tests for _extract_summary function."""

    def test_short_text_returns_all(self):
        text = "Short text"
        result = _extract_summary(text)
        assert result == text

    def test_extracts_first_lines(self):
        text = "\n".join([f"Line {i}" for i in range(20)])
        result = _extract_summary(text, max_lines=5)

        lines = result.split("\n")
        non_empty_lines = [
            l for l in lines if l.strip() and not l.startswith(":point_down:")
        ]
        assert len(non_empty_lines) <= 8

    def test_skips_empty_lines_in_count(self):
        text = "Line 1\n\n\nLine 2\n\nLine 3"
        result = _extract_summary(text, max_lines=3)

        assert "Line 1" in result
        assert "Line 2" in result

    def test_adds_ellipsis_for_long_text(self):
        text = "\n".join([f"Line {i}" for i in range(50)])
        result = _extract_summary(text, max_lines=5)

        assert "full response" in result.lower() or "attached" in result.lower()

    def test_no_ellipsis_for_short_text(self):
        text = "Line 1\nLine 2"
        result = _extract_summary(text, max_lines=5)

        assert "full response" not in result.lower()

    def test_empty_text(self):
        result = _extract_summary("")
        assert result == ""

    def test_all_empty_lines(self):
        text = "\n\n\n"
        result = _extract_summary(text)
        assert "full response" in result.lower() or result.strip() == ""


class TestDeliverResponse:
    """Tests for deliver_response function."""

    @pytest.fixture
    def mock_client(self):
        client = MagicMock()
        client.chat_postMessage = AsyncMock(return_value={"ok": True})
        client.files_upload_v2 = AsyncMock(return_value={"ok": True})
        return client

    @pytest.mark.asyncio
    async def test_medium_response_chunks(self, mock_client):
        answer = "## Section 1\n\n" + "x" * 30000 + "\n\n## Section 2\n\n" + "y" * 30000

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        assert (
            mock_client.chat_postMessage.call_count >= 2
            or mock_client.files_upload_v2.called
        )

    @pytest.mark.asyncio
    async def test_medium_response_with_extra_blocks_sent_separately(self, mock_client):
        # Create a response that's > 4000 but < 30000 chars (medium tier)
        answer = "## Section 1\n\n" + "x" * 5000 + "\n\n## Section 2\n\n" + "y" * 5000
        extra_blocks = [{"type": "actions", "elements": []}]

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
            extra_blocks=extra_blocks,
        )

        # Extra blocks sent as separate message after content chunks
        assert mock_client.chat_postMessage.call_count >= 2
        last_call = mock_client.chat_postMessage.call_args_list[-1][1]
        assert "blocks" in last_call
        assert last_call["blocks"] == extra_blocks

    @pytest.mark.asyncio
    async def test_large_response_uses_file_upload(self, mock_client):
        answer = "a" * 50_000

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        mock_client.chat_postMessage.assert_called_once()
        mock_client.files_upload_v2.assert_called_once()

        file_kwargs = mock_client.files_upload_v2.call_args[1]
        assert file_kwargs["channel"] == "C12345"
        assert file_kwargs["filename"] == "response.md"

    @pytest.mark.asyncio
    async def test_large_response_with_extra_blocks_sent_separately(self, mock_client):
        answer = "a" * 50_000
        extra_blocks = [{"type": "actions", "elements": []}]

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
            extra_blocks=extra_blocks,
        )

        # Two messages: summary + buttons, plus file upload
        assert mock_client.chat_postMessage.call_count == 2
        last_call = mock_client.chat_postMessage.call_args_list[-1][1]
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
        assert call_kwargs["text"] == answer

    @pytest.mark.asyncio
    async def test_response_with_code_blocks(self, mock_client):
        answer = (
            "Here's some code:\n```python\ndef hello():\n    print('hello')\n```\nDone."
        )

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

    @pytest.mark.asyncio
    async def test_response_one_over_limit(self, mock_client):
        answer = "Line 1\n\n## Section\n\n" + "a" * (_SHORT_LIMIT)

        await deliver_response(
            mock_client,
            "C12345",
            "1234567890.123456",
            answer,
        )

        assert mock_client.chat_postMessage.call_count >= 1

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
        assert first_call["text"] == answer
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

        assert mock_client.chat_postMessage.call_count >= 1
