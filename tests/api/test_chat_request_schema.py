"""Tests for the updated ChatRequest schema that accepts both simple and AI SDK formats."""

import pytest

from open_agent_tag.api.schemas import ChatRequest


class TestChatRequestSimpleFormat:
    """Tests for the original simple format: { message, conversation_id }."""

    def test_simple_format_basic(self):
        req = ChatRequest(message="Hello Open Agent Tag")
        assert req.resolve_message_text() == "Hello Open Agent Tag"
        assert req.resolve_conversation_id() is None

    def test_simple_format_with_conversation_id(self):
        req = ChatRequest(message="Hello", conversation_id=12345)
        assert req.resolve_message_text() == "Hello"
        assert req.resolve_conversation_id() == 12345

    def test_simple_format_with_model_and_plan(self):
        req = ChatRequest(
            message="Fix the bug",
            model="claude-sonnet-4-20250514",
            plan_mode=True,
        )
        assert req.resolve_message_text() == "Fix the bug"
        assert req.model == "claude-sonnet-4-20250514"
        assert req.plan_mode is True

    def test_simple_format_empty_message_raises(self):
        req = ChatRequest(message=None, messages=None)
        with pytest.raises(ValueError, match="No message text found"):
            req.resolve_message_text()


class TestChatRequestAISDKFormat:
    """Tests for the AI SDK format: { messages: [...UIMessage], conversationId }."""

    def test_sdk_format_single_user_message(self):
        req = ChatRequest(
            messages=[
                {
                    "id": "msg_1",
                    "role": "user",
                    "parts": [{"type": "text", "text": "What does auth.py do?"}],
                }
            ]
        )
        assert req.resolve_message_text() == "What does auth.py do?"

    def test_sdk_format_with_conversation_id(self):
        req = ChatRequest(
            messages=[
                {
                    "role": "user",
                    "parts": [{"type": "text", "text": "Hello"}],
                }
            ],
            conversationId="12345",
        )
        assert req.resolve_conversation_id() == 12345

    def test_sdk_format_multiple_messages_takes_last_user(self):
        """DefaultChatTransport sends the full message history."""
        req = ChatRequest(
            messages=[
                {
                    "id": "msg_1",
                    "role": "user",
                    "parts": [{"type": "text", "text": "First message"}],
                },
                {
                    "id": "msg_2",
                    "role": "assistant",
                    "parts": [{"type": "text", "text": "Response"}],
                },
                {
                    "id": "msg_3",
                    "role": "user",
                    "parts": [{"type": "text", "text": "Follow-up question"}],
                },
            ],
        )
        assert req.resolve_message_text() == "Follow-up question"

    def test_sdk_format_multiple_parts_takes_first_text(self):
        req = ChatRequest(
            messages=[
                {
                    "role": "user",
                    "parts": [
                        {"type": "file", "url": "data:image/png;base64,..."},
                        {"type": "text", "text": "What is in this image?"},
                    ],
                }
            ],
        )
        assert req.resolve_message_text() == "What is in this image?"

    def test_sdk_format_content_fallback(self):
        """Some transports send content instead of parts."""
        req = ChatRequest(
            messages=[
                {
                    "role": "user",
                    "parts": [],
                    "content": "Fallback content",
                }
            ],
        )
        assert req.resolve_message_text() == "Fallback content"

    def test_sdk_format_conversation_id_string_to_int(self):
        req = ChatRequest(
            messages=[
                {"role": "user", "parts": [{"type": "text", "text": "Hi"}]}
            ],
            conversationId="7199254740992",
        )
        assert req.resolve_conversation_id() == 7199254740992

    def test_sdk_format_invalid_conversation_id(self):
        req = ChatRequest(
            messages=[
                {"role": "user", "parts": [{"type": "text", "text": "Hi"}]}
            ],
            conversationId="not-a-number",
        )
        assert req.resolve_conversation_id() is None

    def test_sdk_format_no_user_message_uses_last(self):
        """Edge case: only assistant messages (shouldn't happen but handle gracefully)."""
        req = ChatRequest(
            messages=[
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "text": "Previous response"}],
                }
            ],
        )
        assert req.resolve_message_text() == "Previous response"


class TestChatRequestPriority:
    """Tests for format priority when both are present."""

    def test_simple_format_takes_priority(self):
        """If both message and messages are present, simple format wins."""
        req = ChatRequest(
            message="Simple message",
            messages=[
                {"role": "user", "parts": [{"type": "text", "text": "SDK message"}]}
            ],
        )
        assert req.resolve_message_text() == "Simple message"

    def test_conversation_id_snake_case_takes_priority(self):
        req = ChatRequest(
            message="Hi",
            conversation_id=111,
            conversationId="222",
        )
        assert req.resolve_conversation_id() == 111


class TestChatRequestValidation:
    """Tests for edge cases and validation."""

    def test_empty_messages_array_raises(self):
        req = ChatRequest(messages=[])
        with pytest.raises(ValueError, match="No message text found"):
            req.resolve_message_text()

    def test_messages_with_no_text_parts_raises(self):
        req = ChatRequest(
            messages=[
                {
                    "role": "user",
                    "parts": [{"type": "file", "url": "data:..."}],
                }
            ],
        )
        with pytest.raises(ValueError, match="No message text found"):
            req.resolve_message_text()

    def test_max_length_message(self):
        """Verify message max_length=100_000 still works."""
        long_msg = "x" * 100_000
        req = ChatRequest(message=long_msg)
        assert req.resolve_message_text() == long_msg

    def test_defaults(self):
        req = ChatRequest(message="Hi")
        assert req.model is None
        assert req.plan_mode is False
        assert req.conversation_id is None
        assert req.conversationId is None
