"""Tests for POST /api/v1/chat — SSE streaming endpoint.

Mocks run_agent() to yield predetermined events. Tests SSE format,
message persistence, conversation auto-creation, and error handling.
"""

from __future__ import annotations

import json
from typing import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.agents.events import (
    AgentStatus,
    Error,
    FileDiff,
    Result,
    RunnerEvent,
    StepFinish,
    StepStart,
    SubagentSpawn,
    TextDelta,
    ToolEnd,
    ToolStart,
)
from open_agent_tag.api.app import create_app
from open_agent_tag.api.deps import get_session_factory
from open_agent_tag.db.engine import get_session
from open_agent_tag.db.models.enums import ConversationSource, MessageRole, MessageType
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.message_repo import MessageRepository
from open_agent_tag.services.app_services import AppServices

pytestmark = pytest.mark.asyncio


# ── Fixtures ──────────────────────────────────────────────────────────────


def _make_mock_services() -> AppServices:
    """Minimal AppServices with mocks for chat tests."""
    return AppServices(
        config=MagicMock(),
        dispatcher=MagicMock(),
        mcp_server=MagicMock(),
        session_store=MagicMock(),
        sdk_manager=MagicMock(),
        worktree_manager=None,
        repo_manager=None,
    )


class _FakeSessionFactory:
    """Wraps the test db_session so MessagePersister can use it.

    MessagePersister calls ``session_factory()`` to get a session.
    In tests, we return the shared transactional session wrapped in a
    context manager that does NOT actually close/commit.
    """

    def __init__(self, session: AsyncSession):
        self._session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *args):
        pass  # Don't close — the test fixture handles rollback


@pytest_asyncio.fixture
async def chat_app(db_session: AsyncSession):
    """Create a test FastAPI app for chat tests."""
    from tests.api.conftest import _InjectClaimsMiddleware

    services = _make_mock_services()
    app = create_app(services)

    # Inject claims middleware — runs before JWTAuthMiddleware (LIFO)
    app.add_middleware(_InjectClaimsMiddleware)

    async def _override_get_session():
        yield db_session

    fake_factory = _FakeSessionFactory(db_session)

    def _override_get_session_factory():
        return fake_factory

    app.dependency_overrides[get_session] = _override_get_session
    app.dependency_overrides[get_session_factory] = _override_get_session_factory
    yield app
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def chat_client(chat_app) -> AsyncClient:
    transport = ASGITransport(app=chat_app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def auth_headers(email: str = "chatuser@example.com") -> dict[str, str]:
    sub = email.split("@")[0].replace(".", "-")
    return {"X-Test-Sub": sub, "X-Test-Email": email}


# ── Helpers ───────────────────────────────────────────────────────────────


def parse_sse_events(text: str) -> list[dict | str]:
    """Parse SSE text into a list of data payloads."""
    events = []
    for line in text.strip().split("\n"):
        line = line.strip()
        if line.startswith("data: "):
            payload = line[6:]
            if payload == "[DONE]":
                events.append("[DONE]")
            else:
                try:
                    events.append(json.loads(payload))
                except json.JSONDecodeError:
                    events.append(payload)
    return events


async def _mock_run_agent_simple(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Simple mock: yields TextDelta + Result."""
    yield TextDelta(text="Hello, world!")
    yield Result(
        sdk_session_id="sdk-test-123",
        context_tokens=1000,
        total_cost_usd=0.01,
        round_count=1,
        last_model="claude-sonnet-4-6",
        usage={"input_tokens": 800, "output_tokens": 200},
        hud_text="1k tokens | $0.01 | 1 turn",
    )


async def _mock_run_agent_with_tools(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock with tool calls.

    Emits tool events via current_tool_emitter (as real SDK hooks do)
    so that tool SSE events reach the hook_sse_queue.
    """
    from open_agent_tag.common.sse_emitter import current_tool_emitter

    yield TextDelta(text="Let me check that.")

    tool_start = ToolStart(
        call_id="call_123",
        tool_name="Read",
        tool_input={"path": "/foo/bar.py"},
    )
    emitter = current_tool_emitter.get()
    await emitter(tool_start)
    yield tool_start

    tool_end = ToolEnd(
        call_id="call_123",
        tool_name="Read",
        tool_input={"path": "/foo/bar.py"},
        output="file contents here",
        is_error=False,
    )
    await emitter(tool_end)
    yield tool_end

    yield TextDelta(text="Here's what I found.")
    yield Result(
        sdk_session_id="sdk-test-456",
        context_tokens=2000,
        total_cost_usd=0.02,
        round_count=1,
        last_model="claude-sonnet-4-6",
    )


async def _mock_run_agent_with_subagent(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock with subagent spawn."""
    yield SubagentSpawn(
        call_id="task_001",
        agent_type="explore",
        task_description="Search the codebase",
    )
    yield TextDelta(text="Found it.", subagent_name="explore")
    yield Result(sdk_session_id="sdk-test-789", context_tokens=500)


async def _mock_run_agent_error(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock that yields an error."""
    yield TextDelta(text="Starting...")
    yield Error(message="Something went wrong", recoverable=False)


# ── SSE format tests ─────────────────────────────────────────────────────


class TestChatSSEFormat:
    """Verify Vercel AI SDK v1 UI Message Stream format."""

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_basic_text_stream(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_simple

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Hello"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert resp.headers.get("x-vercel-ai-ui-message-stream") == "v1"

        events = parse_sse_events(resp.text)
        types = [e.get("type") if isinstance(e, dict) else e for e in events]

        assert "start" in types
        assert "text-start" in types
        assert "text-delta" in types
        assert "text-end" in types
        assert "finish" in types
        assert "[DONE]" in types

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_text_delta_content(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_simple

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Hello"},
            headers=auth_headers(),
        )
        events = parse_sse_events(resp.text)
        text_deltas = [e for e in events if isinstance(e, dict) and e.get("type") == "text-delta"]
        assert len(text_deltas) >= 1
        assert text_deltas[0]["delta"] == "Hello, world!"

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_tool_events(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_with_tools

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Read a file"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200

        events = parse_sse_events(resp.text)
        types = [e.get("type") if isinstance(e, dict) else e for e in events]

        assert "tool-input-start" in types
        assert "tool-input-available" in types
        assert "tool-output-available" in types

        tool_available = next(
            e for e in events if isinstance(e, dict) and e.get("type") == "tool-input-available"
        )
        assert tool_available["toolCallId"] == "call_123"
        assert tool_available["toolName"] == "Read"
        assert tool_available["input"] == {"path": "/foo/bar.py"}

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_subagent_spawn_event(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_with_subagent

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Search codebase"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200

        events = parse_sse_events(resp.text)
        spawn_events = [
            e for e in events if isinstance(e, dict) and e.get("type") == "data-subagent-spawn"
        ]
        assert len(spawn_events) == 1
        assert spawn_events[0]["data"]["agentType"] == "explore"

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_error_event(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_error

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Do something"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200

        events = parse_sse_events(resp.text)
        error_events = [e for e in events if isinstance(e, dict) and e.get("type") == "error"]
        assert len(error_events) == 1
        assert "Something went wrong" in error_events[0]["errorText"]


# ── Conversation management tests ────────────────────────────────────────


class TestChatConversation:
    """Test conversation creation and reuse."""

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_creates_new_conversation(self, mock_run, chat_client, db_session):
        mock_run.side_effect = _mock_run_agent_simple

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Hello"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200

        # Verify conversation was created
        conv_repo = ConversationRepository(db_session)
        from open_agent_tag.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db_session)
        user = await user_repo.get_by_email("chatuser@example.com")
        assert user is not None

        convs = await conv_repo.list_for_user(user.id, limit=10)
        assert len(convs) >= 1
        assert convs[0].source == ConversationSource.WEB
        assert convs[0].title is None

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_reuses_existing_conversation(
        self, mock_run, chat_client, db_session, user_factory, conversation_factory
    ):
        mock_run.side_effect = _mock_run_agent_simple

        user = await user_factory(email="chatuser2@example.com")
        conv = await conversation_factory(owner=user)
        await db_session.flush()

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Follow up", "conversation_id": conv.id},
            headers=auth_headers("chatuser2@example.com"),
        )
        assert resp.status_code == 200

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_conversation_not_found(self, mock_run, chat_client):
        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Hello", "conversation_id": 999999999},
            headers=auth_headers(),
        )
        assert resp.status_code == 404

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_access_denied(
        self, mock_run, chat_client, db_session, user_factory, conversation_factory
    ):
        owner = await user_factory(email="owner@example.com")
        conv = await conversation_factory(owner=owner)
        await db_session.flush()

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Hello", "conversation_id": conv.id},
            headers=auth_headers("other@example.com"),
        )
        assert resp.status_code == 403


# ── Message persistence tests ────────────────────────────────────────────


class TestChatPersistence:
    """Test that messages are persisted correctly as flat rows."""

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_persists_user_and_assistant_messages(self, mock_run, chat_client, db_session):
        mock_run.side_effect = _mock_run_agent_simple

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Test persistence"},
            headers=auth_headers("persist@example.com"),
        )
        assert resp.status_code == 200
        events = parse_sse_events(resp.text)
        types = [e.get("type") if isinstance(e, dict) else e for e in events]
        assert "finish" in types

        # Verify messages in DB
        msg_repo = MessageRepository(db_session)
        from open_agent_tag.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db_session)
        user = await user_repo.get_by_email("persist@example.com")

        conv_repo = ConversationRepository(db_session)
        convs = await conv_repo.list_for_user(user.id, limit=10)
        assert len(convs) >= 1

        messages = await msg_repo.get_conversation_history(convs[0].id, limit=10)
        assert len(messages) == 2

        user_msg = messages[0]
        assert user_msg.role == MessageRole.USER
        assert user_msg.type == MessageType.TEXT
        assert user_msg.text == "Test persistence"

        assistant_msg = messages[1]
        assert assistant_msg.role == MessageRole.ASSISTANT
        assert assistant_msg.type == MessageType.TEXT
        assert assistant_msg.text == "Hello, world!"
        assert assistant_msg.metadata_ is not None
        assert assistant_msg.metadata_["last_model"] == "claude-sonnet-4-6"
        assert assistant_msg.metadata_["total_cost_usd"] == 0.01

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_persists_tool_messages(self, mock_run, chat_client, db_session):
        mock_run.side_effect = _mock_run_agent_with_tools

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Read a file"},
            headers=auth_headers("tooluser@example.com"),
        )
        assert resp.status_code == 200

        msg_repo = MessageRepository(db_session)
        from open_agent_tag.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db_session)
        user = await user_repo.get_by_email("tooluser@example.com")
        conv_repo = ConversationRepository(db_session)
        convs = await conv_repo.list_for_user(user.id, limit=10)

        messages = await msg_repo.get_conversation_history(convs[0].id, limit=10)
        tool_msgs = [m for m in messages if m.type == MessageType.TOOL]
        assert len(tool_msgs) == 1
        tool_data = json.loads(tool_msgs[0].text)
        assert tool_data["tool_name"] == "Read"
        assert tool_data["status"] == "completed"
        assert tool_data["output"] == "file contents here"

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_persists_error_with_partial(self, mock_run, chat_client, db_session):
        mock_run.side_effect = _mock_run_agent_error

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Do something"},
            headers=auth_headers("erroruser@example.com"),
        )
        assert resp.status_code == 200

        msg_repo = MessageRepository(db_session)
        from open_agent_tag.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db_session)
        user = await user_repo.get_by_email("erroruser@example.com")
        conv_repo = ConversationRepository(db_session)
        convs = await conv_repo.list_for_user(user.id, limit=10)

        messages = await msg_repo.get_conversation_history(convs[0].id, limit=10)
        # user msg + partial text + error = 3 messages
        text_msgs = [m for m in messages if m.type == MessageType.TEXT and m.role == MessageRole.ASSISTANT]
        error_msgs = [m for m in messages if m.type == MessageType.ERROR]
        assert len(text_msgs) == 1
        assert text_msgs[0].text == "Starting..."
        assert len(error_msgs) == 1
        error_data = json.loads(error_msgs[0].text)
        assert "Something went wrong" in error_data["message"]


# ── Validation tests ─────────────────────────────────────────────────────


class TestChatValidation:
    """Test request validation."""

    async def test_empty_message_rejected(self, chat_client):
        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": ""},
            headers=auth_headers(),
        )
        assert resp.status_code == 422

    async def test_no_auth_header(self, chat_client):
        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Hello"},
        )
        assert resp.status_code == 401

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_model_flag_passed(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_simple

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Hello", "model": "opus"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_plan_mode_flag_passed(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_simple

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Plan something", "plan_mode": True},
            headers=auth_headers(),
        )
        assert resp.status_code == 200


# ── New event type tests ─────────────────────────────────────────────────


async def _mock_run_agent_with_steps(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock with step boundaries, agent status, and file diff.

    Emits tool events via current_tool_emitter (as real SDK hooks do)
    so that tool SSE events reach the hook_sse_queue.
    """
    from open_agent_tag.common.sse_emitter import current_tool_emitter

    yield StepStart(step_number=1, snapshot="abc123def456")
    yield TextDelta(text="Let me edit that file.")

    tool_start = ToolStart(
        call_id="call_edit",
        tool_name="Edit",
        tool_input={"file_path": "/app/main.py", "old_string": "x = 1", "new_string": "x = 2"},
    )
    emitter = current_tool_emitter.get()
    await emitter(tool_start)
    yield tool_start

    tool_end = ToolEnd(
        call_id="call_edit",
        tool_name="Edit",
        tool_input={"file_path": "/app/main.py", "old_string": "x = 1", "new_string": "x = 2"},
        output="File edited successfully",
        is_error=False,
    )
    await emitter(tool_end)
    yield tool_end
    yield StepFinish(
        step_number=1,
        reason="tool_use",
        snapshot="def456abc789",
        model="claude-sonnet-4-6",
        cost_usd=0.005,
        tokens_input=500,
        tokens_output=100,
        files_changed=["/app/main.py"],
    )
    yield StepStart(step_number=2, snapshot="def456abc789")
    yield TextDelta(text="Done editing.")
    yield StepFinish(
        step_number=2,
        reason="end_turn",
        model="claude-sonnet-4-6",
        cost_usd=0.003,
        tokens_input=600,
        tokens_output=50,
    )
    yield Result(
        sdk_session_id="sdk-steps-123",
        context_tokens=1100,
        total_cost_usd=0.008,
        round_count=2,
        last_model="claude-sonnet-4-6",
    )


async def _mock_run_agent_with_agent_status(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock with subagent lifecycle events."""
    yield StepStart(step_number=1)
    yield SubagentSpawn(
        call_id="task_001",
        agent_type="explore",
        task_description="Search the codebase",
    )
    yield AgentStatus(
        agent_id="task_001",
        agent_name="explore",
        status="thinking",
    )
    yield AgentStatus(
        agent_id="task_001",
        agent_name="explore",
        status="tool_calling",
        current_tool="Grep",
    )
    yield AgentStatus(
        agent_id="task_001",
        agent_name="explore",
        status="done",
    )
    yield TextDelta(text="Found it.")
    yield StepFinish(step_number=1, reason="end_turn", model="claude-sonnet-4-6")
    yield Result(sdk_session_id="sdk-agent-123", context_tokens=500)


class TestChatNewEventTypes:
    """Test 4 new event types: AgentStatus, FileDiff, StepStart, StepFinish."""

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_step_events_in_stream(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_with_steps

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Edit a file"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200

        events = parse_sse_events(resp.text)
        types = [e.get("type") if isinstance(e, dict) else e for e in events]

        assert "data-step-start" in types
        assert "data-step-finish" in types

        step_starts = [
            e for e in events if isinstance(e, dict) and e.get("type") == "data-step-start"
        ]
        assert len(step_starts) == 2
        assert step_starts[0]["data"]["stepNumber"] == 1

        step_finishes = [
            e for e in events if isinstance(e, dict) and e.get("type") == "data-step-finish"
        ]
        assert len(step_finishes) == 2
        assert step_finishes[0]["data"]["reason"] == "tool_use"
        assert step_finishes[0]["data"]["tokensInput"] == 500

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_agent_status_events(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_with_agent_status

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Search"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200

        events = parse_sse_events(resp.text)
        status_events = [
            e for e in events if isinstance(e, dict) and e.get("type") == "data-agent-status"
        ]
        assert len(status_events) == 3
        statuses = [e["data"]["status"] for e in status_events]
        assert statuses == ["thinking", "tool_calling", "done"]
        assert status_events[1]["data"]["currentTool"] == "Grep"

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_file_diff_from_edit_tool(self, mock_run, chat_client):
        mock_run.side_effect = _mock_run_agent_with_steps

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Edit a file"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200

        events = parse_sse_events(resp.text)
        diff_events = [
            e for e in events if isinstance(e, dict) and e.get("type") == "data-file-diff"
        ]
        assert len(diff_events) == 1
        assert diff_events[0]["data"]["path"] == "/app/main.py"
        assert diff_events[0]["data"]["status"] == "modified"
        assert diff_events[0]["data"]["hunks"] is not None

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_new_events_persisted_as_messages(self, mock_run, chat_client, db_session):
        mock_run.side_effect = _mock_run_agent_with_steps

        resp = await chat_client.post(
            "/api/v1/chat",
            json={"message": "Edit a file"},
            headers=auth_headers("stepuser@example.com"),
        )
        assert resp.status_code == 200

        msg_repo = MessageRepository(db_session)
        from open_agent_tag.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db_session)
        user = await user_repo.get_by_email("stepuser@example.com")
        conv_repo = ConversationRepository(db_session)
        convs = await conv_repo.list_for_user(user.id, limit=10)

        messages = await msg_repo.get_conversation_history(convs[0].id, limit=50)

        step_start_msgs = [m for m in messages if m.type == MessageType.STEP_START]
        step_finish_msgs = [m for m in messages if m.type == MessageType.STEP_FINISH]
        file_diff_msgs = [m for m in messages if m.type == MessageType.FILE_DIFF]

        assert len(step_start_msgs) == 2
        assert len(step_finish_msgs) == 2
        assert len(file_diff_msgs) == 1
        assert json.loads(step_start_msgs[0].text)["step_number"] == 1
        assert json.loads(step_finish_msgs[0].text)["reason"] == "tool_use"
        assert json.loads(file_diff_msgs[0].text)["path"] == "/app/main.py"


# ── Title Generation Tests ───────────────────────────────────────────────


@pytest.fixture
def chat_app_with_title(db_session: AsyncSession):
    """Chat app fixture with a mocked TitleGenerator on services."""
    from tests.api.conftest import _InjectClaimsMiddleware

    services = _make_mock_services()
    title_gen = AsyncMock()
    title_gen.generate = AsyncMock(return_value="Test Conversation Title")
    services.title_generator = title_gen

    app = create_app(services)
    app.add_middleware(_InjectClaimsMiddleware)

    async def _override_get_session():
        yield db_session

    fake_factory = _FakeSessionFactory(db_session)

    def _override_get_session_factory():
        return fake_factory

    app.dependency_overrides[get_session] = _override_get_session
    app.dependency_overrides[get_session_factory] = _override_get_session_factory
    return app, title_gen


@pytest_asyncio.fixture
async def title_client(chat_app_with_title) -> AsyncClient:
    app, _ = chat_app_with_title
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


class TestTitleGeneration:
    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_title_generated_on_first_exchange(
        self, mock_run, chat_app_with_title, db_session
    ):
        app, title_gen = chat_app_with_title
        mock_run.side_effect = _mock_run_agent_simple

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/chat",
                json={"message": "How do I deploy to production?"},
                headers=auth_headers("title-test@example.com"),
            )

        assert resp.status_code == 200
        events = parse_sse_events(resp.text)

        title_events = [
            e for e in events if isinstance(e, dict) and e.get("type") == "data-title-update"
        ]
        assert len(title_events) == 1
        assert title_events[0]["data"]["title"] == "Test Conversation Title"

        title_idx = events.index(title_events[0])
        finish_events = [e for e in events if isinstance(e, dict) and e.get("type") == "finish"]
        assert len(finish_events) == 1
        finish_idx = events.index(finish_events[0])
        assert title_idx < finish_idx

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_no_title_on_existing_conversation(
        self, mock_run, chat_app_with_title, db_session, user_factory
    ):
        app, title_gen = chat_app_with_title
        mock_run.side_effect = _mock_run_agent_simple

        user = await user_factory(email="notitle@example.com")
        conv_repo = ConversationRepository(db_session)
        conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)
        await conv_repo.update_title(conv.id, "Existing Title")
        await db_session.flush()

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/chat",
                json={"message": "Follow-up question", "conversation_id": conv.id},
                headers=auth_headers("notitle@example.com"),
            )

        assert resp.status_code == 200
        events = parse_sse_events(resp.text)

        title_events = [
            e for e in events if isinstance(e, dict) and e.get("type") == "data-title-update"
        ]
        assert len(title_events) == 0
        title_gen.generate.assert_not_called()

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_title_failure_does_not_break_stream(
        self, mock_run, chat_app_with_title, db_session
    ):
        app, title_gen = chat_app_with_title
        title_gen.generate = AsyncMock(side_effect=Exception("Haiku down"))
        mock_run.side_effect = _mock_run_agent_simple

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/chat",
                json={"message": "Test question"},
                headers=auth_headers("titlefail@example.com"),
            )

        assert resp.status_code == 200
        events = parse_sse_events(resp.text)

        title_events = [
            e for e in events if isinstance(e, dict) and e.get("type") == "data-title-update"
        ]
        assert len(title_events) == 0

        assert any(isinstance(e, dict) and e.get("type") == "finish" for e in events)
        assert "[DONE]" in events
