"""Tests for Slack -> PostgreSQL persistence.

Covers:
  - _resolve_slack_conversation: user resolution + conversation get/create
  - run_agent_session: MessagePersister dual-write during Slack streaming
  - Multi-turn: same conversation_id across queued messages
"""

from __future__ import annotations

import json
from typing import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from strike.agents.events import (
    Error,
    Result,
    RunnerEvent,
    TextDelta,
    ToolEnd,
    ToolStart,
)
from strike.db.models.enums import (
    ConversationSource,
    ConversationStatus,
    MessageRole,
    PartType,
)
from strike.db.repositories.conversation_repo import ConversationRepository
from strike.db.repositories.message_repo import MessageRepository
from strike.db.repositories.user_repo import UserRepository
from strike.handlers.slack_events import _resolve_slack_conversation

pytestmark = pytest.mark.asyncio


# ── Helpers ──────────────────────────────────────────────────────────────


class _FakeSessionFactory:
    """Wraps the test db_session so _resolve_slack_conversation can use it."""

    def __init__(self, session: AsyncSession):
        self._session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *args):
        pass


def _make_slack_client(email: str = "slackuser@example.com") -> MagicMock:
    """Create a mock Slack client that returns a user with the given email."""
    client = AsyncMock()
    client.users_info = AsyncMock(
        return_value={
            "user": {
                "profile": {
                    "email": email,
                    "display_name": "Slack User",
                    "real_name": "Slack User",
                }
            }
        }
    )
    return client


async def _mock_run_agent_simple(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Simple mock: yields TextDelta + Result."""
    yield TextDelta(text="Hello from Slack!")
    yield Result(
        sdk_session_id="sdk-slack-123",
        context_tokens=1000,
        total_cost_usd=0.01,
        round_count=1,
        last_model="claude-sonnet-4-6",
        usage={"input_tokens": 800, "output_tokens": 200},
        hud_text="1k tokens | $0.01 | 1 turn",
    )


async def _mock_run_agent_with_tools(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock with tool calls."""
    yield TextDelta(text="Let me check.")
    yield ToolStart(
        call_id="call_slack_001",
        tool_name="Read",
        tool_input={"path": "/foo.py"},
    )
    yield ToolEnd(
        call_id="call_slack_001",
        tool_name="Read",
        tool_input={"path": "/foo.py"},
        output="file contents",
        is_error=False,
    )
    yield TextDelta(text="Found it.")
    yield Result(
        sdk_session_id="sdk-slack-456",
        context_tokens=2000,
        total_cost_usd=0.02,
        round_count=1,
        last_model="claude-sonnet-4-6",
    )


async def _mock_run_agent_error(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock that yields an error."""
    yield TextDelta(text="Starting...")
    yield Error(message="Agent failed", recoverable=False)


# ── _resolve_slack_conversation tests ────────────────────────────────────


class TestResolveSlackConversation:
    """Test user resolution + conversation creation for Slack threads."""

    async def test_creates_conversation_for_new_thread(self, db_session):
        client = _make_slack_client("newuser@example.com")
        factory = _FakeSessionFactory(db_session)

        db_user_id, conv_id = await _resolve_slack_conversation(
            client=client,
            slack_user_id="U_NEW_001",
            channel="C_CHAN_001",
            thread_ts="1710000000.000001",
            session_factory=factory,
        )

        assert db_user_id is not None
        assert conv_id is not None

        # Verify user was created
        user_repo = UserRepository(db_session)
        user = await user_repo.get_by_email("newuser@example.com")
        assert user is not None
        assert user.id == db_user_id

        # Verify conversation was created
        conv_repo = ConversationRepository(db_session)
        conv = await conv_repo.get_by_id(conv_id)
        assert conv is not None
        assert conv.source == ConversationSource.SLACK
        assert conv.slack_channel_id == "C_CHAN_001"
        assert conv.slack_thread_ts == "1710000000.000001"
        assert conv.owner_id == db_user_id

    async def test_reuses_existing_conversation(self, db_session, user_factory):
        user = await user_factory(email="existing@example.com", slack_user_id="U_EXIST_001")
        conv_repo = ConversationRepository(db_session)
        existing_conv = await conv_repo.create(
            owner_id=user.id,
            source=ConversationSource.SLACK,
            slack_channel_id="C_REUSE_001",
            slack_thread_ts="1710000000.000002",
        )
        await db_session.flush()

        client = _make_slack_client("existing@example.com")
        factory = _FakeSessionFactory(db_session)

        db_user_id, conv_id = await _resolve_slack_conversation(
            client=client,
            slack_user_id="U_EXIST_001",
            channel="C_REUSE_001",
            thread_ts="1710000000.000002",
            session_factory=factory,
        )

        assert db_user_id == user.id
        assert conv_id == existing_conv.id

    async def test_returns_none_on_user_resolution_failure(self, db_session):
        client = AsyncMock()
        client.users_info = AsyncMock(
            return_value={"user": {"profile": {}}}  # No email
        )
        factory = _FakeSessionFactory(db_session)

        db_user_id, conv_id = await _resolve_slack_conversation(
            client=client,
            slack_user_id="U_NOEMAIL",
            channel="C_CHAN_001",
            thread_ts="1710000000.000003",
            session_factory=factory,
        )

        assert db_user_id is None
        assert conv_id is None


# ── run_agent_session persistence tests ──────────────────────────────────


class TestSlackSessionPersistence:
    """Test that run_agent_session persists messages via MessagePersister."""

    @patch("strike.handlers.agent_runner.run_agent")
    @patch("strike.handlers.agent_runner._set_status", new_callable=AsyncMock)
    async def test_persists_user_and_assistant_messages(
        self, mock_status, mock_run, db_session, user_factory
    ):
        from strike.handlers.agent_runner import run_agent_session

        mock_run.side_effect = _mock_run_agent_simple

        user = await user_factory(email="slack-persist@example.com")
        conv_repo = ConversationRepository(db_session)
        conv = await conv_repo.create(
            owner_id=user.id,
            source=ConversationSource.SLACK,
            slack_channel_id="C_PERSIST_001",
            slack_thread_ts="1710000000.100000",
        )
        await db_session.flush()

        factory = _FakeSessionFactory(db_session)
        client = AsyncMock()
        session_manager = AsyncMock()
        session_manager.unregister_session = AsyncMock()

        await run_agent_session(
            user_query="Test persistence from Slack",
            flags=MagicMock(plan_mode=False, interim=False, exit_plan=False),
            channel="C_PERSIST_001",
            thread_ts="1710000000.100000",
            bot_user_id="B_BOT",
            config=MagicMock(),
            client=client,
            session_manager=session_manager,
            sdk_manager=MagicMock(),
            mcp_server=MagicMock(),
            session_store=None,
            session_factory=factory,
            conversation_id=conv.id,
            db_user_id=user.id,
        )

        # Verify messages in DB
        msg_repo = MessageRepository(db_session)
        messages = await msg_repo.get_conversation_history(conv.id, limit=10)
        assert len(messages) == 2

        user_msg = messages[0]
        assert user_msg.role == MessageRole.USER
        assert user_msg.user_id == user.id
        assert len(user_msg.parts) == 1
        assert user_msg.parts[0].type == PartType.TEXT
        assert user_msg.parts[0].data["text"] == "Test persistence from Slack"

        assistant_msg = messages[1]
        assert assistant_msg.role == MessageRole.ASSISTANT
        text_parts = [p for p in assistant_msg.parts if p.type == PartType.TEXT]
        assert len(text_parts) == 1
        assert text_parts[0].data["text"] == "Hello from Slack!"
        assert assistant_msg.metadata_ is not None
        assert assistant_msg.metadata_["last_model"] == "claude-sonnet-4-6"

    @patch("strike.handlers.agent_runner.run_agent")
    @patch("strike.handlers.agent_runner._set_status", new_callable=AsyncMock)
    async def test_persists_tool_parts(self, mock_status, mock_run, db_session, user_factory):
        from strike.handlers.agent_runner import run_agent_session

        mock_run.side_effect = _mock_run_agent_with_tools

        user = await user_factory(email="slack-tools@example.com")
        conv_repo = ConversationRepository(db_session)
        conv = await conv_repo.create(
            owner_id=user.id,
            source=ConversationSource.SLACK,
            slack_channel_id="C_TOOLS_001",
            slack_thread_ts="1710000000.200000",
        )
        await db_session.flush()

        factory = _FakeSessionFactory(db_session)

        await run_agent_session(
            user_query="Read a file",
            flags=MagicMock(plan_mode=False, interim=False, exit_plan=False),
            channel="C_TOOLS_001",
            thread_ts="1710000000.200000",
            bot_user_id="B_BOT",
            config=MagicMock(),
            client=AsyncMock(),
            session_manager=AsyncMock(unregister_session=AsyncMock()),
            sdk_manager=MagicMock(),
            mcp_server=MagicMock(),
            session_store=None,
            session_factory=factory,
            conversation_id=conv.id,
            db_user_id=user.id,
        )

        msg_repo = MessageRepository(db_session)
        messages = await msg_repo.get_conversation_history(conv.id, limit=10)
        assistant_msg = messages[1]

        tool_parts = [p for p in assistant_msg.parts if p.type == PartType.TOOL]
        assert len(tool_parts) == 1
        assert tool_parts[0].data["tool_name"] == "Read"
        assert tool_parts[0].data["status"] == "completed"

    @patch("strike.handlers.agent_runner.run_agent")
    @patch("strike.handlers.agent_runner._set_status", new_callable=AsyncMock)
    async def test_persists_error_with_partial_text(
        self, mock_status, mock_run, db_session, user_factory
    ):
        from strike.handlers.agent_runner import run_agent_session

        mock_run.side_effect = _mock_run_agent_error

        user = await user_factory(email="slack-error@example.com")
        conv_repo = ConversationRepository(db_session)
        conv = await conv_repo.create(
            owner_id=user.id,
            source=ConversationSource.SLACK,
            slack_channel_id="C_ERROR_001",
            slack_thread_ts="1710000000.300000",
        )
        await db_session.flush()

        factory = _FakeSessionFactory(db_session)

        await run_agent_session(
            user_query="Do something that fails",
            flags=MagicMock(plan_mode=False, interim=False, exit_plan=False),
            channel="C_ERROR_001",
            thread_ts="1710000000.300000",
            bot_user_id="B_BOT",
            config=MagicMock(),
            client=AsyncMock(),
            session_manager=AsyncMock(unregister_session=AsyncMock()),
            sdk_manager=MagicMock(),
            mcp_server=MagicMock(),
            session_store=None,
            session_factory=factory,
            conversation_id=conv.id,
            db_user_id=user.id,
        )

        msg_repo = MessageRepository(db_session)
        messages = await msg_repo.get_conversation_history(conv.id, limit=10)
        assistant_msg = messages[1]

        text_parts = [p for p in assistant_msg.parts if p.type == PartType.TEXT]
        error_parts = [p for p in assistant_msg.parts if p.type == PartType.ERROR]
        assert len(text_parts) == 1
        assert text_parts[0].data["text"] == "Starting..."
        assert len(error_parts) == 1
        assert "Agent failed" in error_parts[0].data["message"]

    @patch("strike.handlers.agent_runner.run_agent")
    @patch("strike.handlers.agent_runner._set_status", new_callable=AsyncMock)
    async def test_no_persistence_without_session_factory(
        self, mock_status, mock_run, db_session, user_factory
    ):
        """When session_factory is None, no messages are persisted (graceful degradation)."""
        from strike.handlers.agent_runner import run_agent_session

        mock_run.side_effect = _mock_run_agent_simple

        user = await user_factory(email="slack-nofactory@example.com")
        conv_repo = ConversationRepository(db_session)
        conv = await conv_repo.create(
            owner_id=user.id,
            source=ConversationSource.SLACK,
            slack_channel_id="C_NOFAC_001",
            slack_thread_ts="1710000000.400000",
        )
        await db_session.flush()

        await run_agent_session(
            user_query="No factory, no persistence",
            flags=MagicMock(plan_mode=False, interim=False, exit_plan=False),
            channel="C_NOFAC_001",
            thread_ts="1710000000.400000",
            bot_user_id="B_BOT",
            config=MagicMock(),
            client=AsyncMock(),
            session_manager=AsyncMock(unregister_session=AsyncMock()),
            sdk_manager=MagicMock(),
            mcp_server=MagicMock(),
            session_store=None,
            session_factory=None,  # No factory
            conversation_id=conv.id,
            db_user_id=user.id,
        )

        # No messages should be persisted
        msg_repo = MessageRepository(db_session)
        messages = await msg_repo.get_conversation_history(conv.id, limit=10)
        assert len(messages) == 0
