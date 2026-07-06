"""Tests for real-time tool call streaming via ContextVar + dual generator merge.

Verifies the core behaviour change:
  - ToolStart/ToolEnd SSE events arrive via hook emitter (real-time)
  - ToolStart/ToolEnd from the agent generator are persisted to DB but NOT
    double-emitted as SSE
  - FileDiff events are still derived from ToolEnd and emitted as SSE
  - Non-tool events (TextDelta, StepStart, etc.) flow through normally
  - The merged stream terminates cleanly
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
    Error,
    FileDiff,
    Result,
    RunnerEvent,
    StepFinish,
    StepStart,
    TextDelta,
    ToolEnd,
    ToolStart,
)
from open_agent_tag.api.app import create_app
from open_agent_tag.api.deps import get_session_factory
from open_agent_tag.db.engine import get_session
from open_agent_tag.db.models.enums import MessageType
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.message_repo import MessageRepository
from open_agent_tag.services.app_services import AppServices

pytestmark = pytest.mark.asyncio


# ── Fixtures (same pattern as test_chat.py) ──────────────────────────────


def _make_mock_services() -> AppServices:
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
    def __init__(self, session: AsyncSession):
        self._session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *args):
        pass


@pytest_asyncio.fixture
async def rt_app(db_session: AsyncSession):
    from tests.api.conftest import _InjectClaimsMiddleware

    services = _make_mock_services()
    app = create_app(services)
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
async def rt_client(rt_app) -> AsyncClient:
    transport = ASGITransport(app=rt_app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def auth_headers(email: str = "rt-test@example.com") -> dict[str, str]:
    sub = email.split("@")[0].replace(".", "-")
    return {"X-Test-Sub": sub, "X-Test-Email": email}


def parse_sse_events(text: str) -> list[dict | str]:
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


# ── Mock generators ──────────────────────────────────────────────────────


async def _mock_tool_with_emitter(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Simulates real hook behaviour: emitter is called for tool events,
    then events are yielded for DB persistence."""
    from open_agent_tag.common.sse_emitter import current_tool_emitter

    emitter = current_tool_emitter.get()

    yield TextDelta(text="Searching...")

    ts = ToolStart(
        call_id="call_rt_001",
        tool_name="Grep",
        tool_input={"pattern": "def main"},
    )
    await emitter(ts)
    yield ts

    te = ToolEnd(
        call_id="call_rt_001",
        tool_name="Grep",
        tool_input={"pattern": "def main"},
        output="main.py:10: def main():",
        is_error=False,
    )
    await emitter(te)
    yield te

    yield TextDelta(text="Found it!")
    yield Result(sdk_session_id="sdk-rt-001", context_tokens=500)


async def _mock_file_edit_with_emitter(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock that edits a file — tests FileDiff derivation from ToolEnd."""
    from open_agent_tag.common.sse_emitter import current_tool_emitter

    emitter = current_tool_emitter.get()

    ts = ToolStart(
        call_id="call_edit_rt",
        tool_name="Edit",
        tool_input={
            "file_path": "/src/app.py",
            "old_string": "x = 1",
            "new_string": "x = 42",
        },
    )
    await emitter(ts)
    yield ts

    te = ToolEnd(
        call_id="call_edit_rt",
        tool_name="Edit",
        tool_input={
            "file_path": "/src/app.py",
            "old_string": "x = 1",
            "new_string": "x = 42",
        },
        output="File edited successfully",
        is_error=False,
    )
    await emitter(te)
    yield te

    yield Result(sdk_session_id="sdk-rt-002", context_tokens=300)


async def _mock_no_emitter_tools(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock that does NOT call the emitter — simulates what happens if hooks
    don't fire (e.g. non-web transport). Tool events should still be persisted
    but NO tool SSE events should appear."""
    yield TextDelta(text="Working...")

    yield ToolStart(
        call_id="call_no_emit",
        tool_name="Read",
        tool_input={"path": "/x.py"},
    )
    yield ToolEnd(
        call_id="call_no_emit",
        tool_name="Read",
        tool_input={"path": "/x.py"},
        output="contents",
        is_error=False,
    )

    yield TextDelta(text="Done.")
    yield Result(sdk_session_id="sdk-rt-003", context_tokens=200)


async def _mock_multiple_tools(**kwargs) -> AsyncGenerator[RunnerEvent, None]:
    """Mock with multiple sequential tool calls."""
    from open_agent_tag.common.sse_emitter import current_tool_emitter

    emitter = current_tool_emitter.get()

    yield TextDelta(text="Let me check two files.")

    for i, fname in enumerate(["file_a.py", "file_b.py"]):
        call_id = f"call_multi_{i}"
        ts = ToolStart(
            call_id=call_id,
            tool_name="Read",
            tool_input={"path": f"/src/{fname}"},
        )
        await emitter(ts)
        yield ts

        te = ToolEnd(
            call_id=call_id,
            tool_name="Read",
            tool_input={"path": f"/src/{fname}"},
            output=f"contents of {fname}",
            is_error=False,
        )
        await emitter(te)
        yield te

    yield TextDelta(text="Both files read.")
    yield Result(sdk_session_id="sdk-rt-004", context_tokens=800)


# ── Tests ────────────────────────────────────────────────────────────────


class TestRealTimeToolSSE:
    """Verify that tool SSE events arrive via hook emitter."""

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_tool_sse_events_present(self, mock_run, rt_client):
        """Tool events emitted via hook should appear in SSE stream."""
        mock_run.side_effect = _mock_tool_with_emitter

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Search"},
            headers=auth_headers(),
        )
        assert resp.status_code == 200

        events = parse_sse_events(resp.text)
        types = [e.get("type") if isinstance(e, dict) else e for e in events]

        assert "tool-input-start" in types
        assert "tool-input-available" in types
        assert "tool-output-available" in types

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_tool_events_not_duplicated(self, mock_run, rt_client):
        """Tool SSE events should appear exactly once (from hooks, not from generator)."""
        mock_run.side_effect = _mock_tool_with_emitter

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Search"},
            headers=auth_headers("nodupe@example.com"),
        )
        events = parse_sse_events(resp.text)

        tool_starts = [
            e for e in events
            if isinstance(e, dict) and e.get("type") == "tool-input-start"
        ]
        tool_outputs = [
            e for e in events
            if isinstance(e, dict) and e.get("type") == "tool-output-available"
        ]
        # Exactly one start and one output for our single tool call
        assert len(tool_starts) == 1
        assert len(tool_outputs) == 1

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_no_tool_sse_without_emitter(self, mock_run, rt_client):
        """When hooks don't call emitter, tool SSE events should NOT appear."""
        mock_run.side_effect = _mock_no_emitter_tools

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Work"},
            headers=auth_headers("noemit@example.com"),
        )
        events = parse_sse_events(resp.text)
        types = [e.get("type") if isinstance(e, dict) else e for e in events]

        # No tool SSE events since emitter wasn't called
        assert "tool-input-start" not in types
        assert "tool-input-available" not in types
        assert "tool-output-available" not in types

        # But text and finish should still be present
        assert "text-delta" in types
        assert "finish" in types

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_multiple_tools_all_appear(self, mock_run, rt_client):
        """Multiple tool calls should each produce SSE events."""
        mock_run.side_effect = _mock_multiple_tools

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Check files"},
            headers=auth_headers("multi@example.com"),
        )
        events = parse_sse_events(resp.text)

        tool_starts = [
            e for e in events
            if isinstance(e, dict) and e.get("type") == "tool-input-start"
        ]
        tool_outputs = [
            e for e in events
            if isinstance(e, dict) and e.get("type") == "tool-output-available"
        ]
        assert len(tool_starts) == 2
        assert len(tool_outputs) == 2

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_text_interleaved_with_tools(self, mock_run, rt_client):
        """Text deltas and tool events should both appear in the stream."""
        mock_run.side_effect = _mock_tool_with_emitter

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Search"},
            headers=auth_headers("interleave@example.com"),
        )
        events = parse_sse_events(resp.text)
        types = [e.get("type") if isinstance(e, dict) else e for e in events]

        # Both text and tool events present in stream
        text_indices = [i for i, t in enumerate(types) if t == "text-delta"]
        tool_start_idx = types.index("tool-input-start")

        assert len(text_indices) >= 2  # "Searching..." and "Found it!"
        assert "tool-input-start" in types
        assert "tool-output-available" in types

        # At least one text before the tool events
        assert any(i < tool_start_idx for i in text_indices)


class TestRealTimeToolPersistence:
    """Verify that tool events are still persisted to DB."""

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_tool_messages_persisted(self, mock_run, rt_client, db_session):
        mock_run.side_effect = _mock_tool_with_emitter

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Search code"},
            headers=auth_headers("persist-rt@example.com"),
        )
        assert resp.status_code == 200

        msg_repo = MessageRepository(db_session)
        from open_agent_tag.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db_session)
        user = await user_repo.get_by_email("persist-rt@example.com")
        conv_repo = ConversationRepository(db_session)
        convs = await conv_repo.list_for_user(user.id, limit=10)

        messages = await msg_repo.get_conversation_history(convs[0].id, limit=50)
        tool_msgs = [m for m in messages if m.type == MessageType.TOOL]
        assert len(tool_msgs) == 1

        tool_data = json.loads(tool_msgs[0].text)
        assert tool_data["tool_name"] == "Grep"
        assert tool_data["status"] == "completed"
        assert tool_data["output"] == "main.py:10: def main():"

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_tools_persisted_even_without_emitter(self, mock_run, rt_client, db_session):
        """Even if hooks don't call emitter, tool events from generator are persisted."""
        mock_run.side_effect = _mock_no_emitter_tools

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Work"},
            headers=auth_headers("noemit-persist@example.com"),
        )
        assert resp.status_code == 200

        msg_repo = MessageRepository(db_session)
        from open_agent_tag.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db_session)
        user = await user_repo.get_by_email("noemit-persist@example.com")
        conv_repo = ConversationRepository(db_session)
        convs = await conv_repo.list_for_user(user.id, limit=10)

        messages = await msg_repo.get_conversation_history(convs[0].id, limit=50)
        tool_msgs = [m for m in messages if m.type == MessageType.TOOL]
        assert len(tool_msgs) == 1
        assert json.loads(tool_msgs[0].text)["status"] == "completed"


class TestRealTimeFileDiff:
    """Verify FileDiff is still derived from ToolEnd and emitted via SSE."""

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_file_diff_emitted_for_edit(self, mock_run, rt_client):
        mock_run.side_effect = _mock_file_edit_with_emitter

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Edit file"},
            headers=auth_headers("diff@example.com"),
        )
        events = parse_sse_events(resp.text)

        diff_events = [
            e for e in events
            if isinstance(e, dict) and e.get("type") == "data-file-diff"
        ]
        assert len(diff_events) == 1
        assert diff_events[0]["data"]["path"] == "/src/app.py"
        assert diff_events[0]["data"]["status"] == "modified"
        assert diff_events[0]["data"]["hunks"] is not None

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_file_diff_persisted(self, mock_run, rt_client, db_session):
        mock_run.side_effect = _mock_file_edit_with_emitter

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Edit file"},
            headers=auth_headers("diff-persist@example.com"),
        )
        assert resp.status_code == 200

        msg_repo = MessageRepository(db_session)
        from open_agent_tag.db.repositories.user_repo import UserRepository

        user_repo = UserRepository(db_session)
        user = await user_repo.get_by_email("diff-persist@example.com")
        conv_repo = ConversationRepository(db_session)
        convs = await conv_repo.list_for_user(user.id, limit=10)

        messages = await msg_repo.get_conversation_history(convs[0].id, limit=50)
        diff_msgs = [m for m in messages if m.type == MessageType.FILE_DIFF]
        assert len(diff_msgs) == 1
        diff_data = json.loads(diff_msgs[0].text)
        assert diff_data["path"] == "/src/app.py"


class TestMergedStreamTermination:
    """Verify the merged stream terminates cleanly."""

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_stream_ends_with_finish_and_done(self, mock_run, rt_client):
        mock_run.side_effect = _mock_tool_with_emitter

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Go"},
            headers=auth_headers("term@example.com"),
        )
        events = parse_sse_events(resp.text)
        types = [e.get("type") if isinstance(e, dict) else e for e in events]

        assert types[-2] == "finish"
        assert types[-1] == "[DONE]"

    @patch("open_agent_tag.api.routes.chat.run_agent")
    async def test_error_event_terminates_cleanly(self, mock_run, rt_client):
        async def _mock_error(**kwargs):
            yield TextDelta(text="Starting...")
            yield Error(message="boom", recoverable=False)

        mock_run.side_effect = _mock_error

        resp = await rt_client.post(
            "/api/v1/chat",
            json={"message": "Fail"},
            headers=auth_headers("err@example.com"),
        )
        events = parse_sse_events(resp.text)
        types = [e.get("type") if isinstance(e, dict) else e for e in events]

        assert "error" in types
        assert "[DONE]" in types
