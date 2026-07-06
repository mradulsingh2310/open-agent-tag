"""Tests for src/open_agent_tag/handlers/stream_manager.py — Slack streaming message manager."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from open_agent_tag.handlers.stream_manager import StreamSession, current_stream, detect_phase


class TestStreamSession:
    """Tests for StreamSession lifecycle."""

    def _make_client(self, ts: str = "1503435956.000247") -> AsyncMock:
        client = AsyncMock()
        client.chat_startStream.return_value = {"ok": True, "channel": "C123", "ts": ts}
        return client

    @pytest.mark.asyncio
    async def test_start_success(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")

        result = await session.start("plan")

        assert result is True
        assert session.is_active is True
        client.chat_startStream.assert_awaited_once_with(
            channel="C123",
            thread_ts="ts123",
            task_display_mode="plan",
        )

    @pytest.mark.asyncio
    async def test_start_no_stream_id(self):
        client = AsyncMock()
        client.chat_startStream.return_value = {}
        session = StreamSession(client, "C123", "ts123")

        result = await session.start()

        assert result is False
        assert session.is_active is False

    @pytest.mark.asyncio
    async def test_start_attribute_error_fallback(self):
        """AttributeError (missing API method) returns False gracefully."""
        client = MagicMock()
        del client.chat_startStream  # simulate missing method
        session = StreamSession(client, "C123", "ts123")

        result = await session.start()

        assert result is False
        assert session.is_active is False

    @pytest.mark.asyncio
    async def test_start_exception_fallback(self):
        client = AsyncMock()
        client.chat_startStream.side_effect = Exception("API error")
        session = StreamSession(client, "C123", "ts123")

        result = await session.start()

        assert result is False

    @pytest.mark.asyncio
    async def test_append_text(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.append_text("Hello world")

        client.chat_appendStream.assert_awaited_once_with(
            ts="1503435956.000247",
            channel="C123",
            markdown_text="",
            chunks=[{"type": "markdown_text", "text": "Hello world"}],
        )

    @pytest.mark.asyncio
    async def test_append_text_noop_when_not_active(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        # Don't start

        await session.append_text("Hello")

        client.chat_appendStream.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_append_task_in_progress(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.append_task("tool_1", "Searching code...", "in_progress")

        client.chat_appendStream.assert_awaited()
        call_kwargs = client.chat_appendStream.call_args.kwargs
        chunk = call_kwargs["chunks"][0]
        assert chunk["type"] == "task_update"
        assert chunk["id"] == "tool_1"
        assert chunk["title"] == "Searching code..."
        assert chunk["status"] == "in_progress"

    @pytest.mark.asyncio
    async def test_append_task_with_details(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.append_task("t1", "Reading file", "complete", details="50 lines")

        chunk = client.chat_appendStream.call_args.kwargs["chunks"][0]
        assert chunk["details"] == "50 lines"
        assert chunk["status"] == "complete"

    @pytest.mark.asyncio
    async def test_append_task_error_swallowed(self):
        client = self._make_client()
        client.chat_appendStream.side_effect = Exception("network error")
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        # Should not raise
        await session.append_task("t1", "Search", "in_progress")

    @pytest.mark.asyncio
    async def test_append_text_always_passes_markdown_text_empty(self):
        """markdown_text="" must always be passed alongside chunks."""
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.append_text("test")

        call_kwargs = client.chat_appendStream.call_args.kwargs
        assert call_kwargs["markdown_text"] == ""
        assert call_kwargs["chunks"] == [{"type": "markdown_text", "text": "test"}]

    @pytest.mark.asyncio
    async def test_append_subagent_spawn(self):
        """append_subagent_spawn creates an in_progress card with spawn_ prefix."""
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.append_subagent_spawn(task_id="tool_42", agent_type="bug-detective")

        call_kwargs = client.chat_appendStream.call_args.kwargs
        chunk = call_kwargs["chunks"][0]
        assert chunk["id"] == "spawn_tool_42"
        assert chunk["title"] == "Delegating to bug-detective..."
        assert chunk["status"] == "in_progress"

    @pytest.mark.asyncio
    async def test_complete_subagent_spawn(self):
        """complete_subagent_spawn marks spawn card as complete."""
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.complete_subagent_spawn(task_id="tool_42", agent_type="bug-detective")

        call_kwargs = client.chat_appendStream.call_args.kwargs
        chunk = call_kwargs["chunks"][0]
        assert chunk["id"] == "spawn_tool_42"
        assert chunk["title"] == "Delegated to bug-detective"
        assert chunk["status"] == "complete"

    @pytest.mark.asyncio
    async def test_stop(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.stop()

        assert session.is_active is False
        # stop() with no tasks passes no blocks
        client.chat_stopStream.assert_awaited_once_with(
            ts="1503435956.000247",
            channel="C123",
        )

    @pytest.mark.asyncio
    async def test_stop_idempotent(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")
        await session.start()

        await session.stop()
        await session.stop()

        # Only called once
        assert client.chat_stopStream.await_count == 1

    @pytest.mark.asyncio
    async def test_stop_noop_when_never_started(self):
        client = self._make_client()
        session = StreamSession(client, "C123", "ts123")

        await session.stop()

        client.chat_stopStream.assert_not_awaited()


class TestCurrentStreamContextVar:
    """Tests for the current_stream ContextVar."""

    def test_default_is_none(self):
        assert current_stream.get(None) is None

    def test_set_and_get(self):
        client = AsyncMock()
        session = StreamSession(client, "C123", "ts123")
        token = current_stream.set(session)

        assert current_stream.get() is session

        current_stream.reset(token)

    def test_reset_to_none(self):
        token = current_stream.set(None)
        assert current_stream.get(None) is None
        current_stream.reset(token)


class TestUpdatePlanTitle:
    """Tests for StreamSession.update_plan_title()."""

    def _make_session(self):
        client = AsyncMock()
        client.chat_startStream.return_value = {"ok": True, "ts": "stream_ts"}
        return client, StreamSession(client, "C123", "ts123")

    @pytest.mark.asyncio
    async def test_update_plan_title_sends_plan_update_chunk(self):
        client, session = self._make_session()
        await session.start()

        await session.update_plan_title("Searching codebase...")

        call_kwargs = client.chat_appendStream.call_args.kwargs
        assert call_kwargs["chunks"] == [{"type": "plan_update", "title": "Searching codebase..."}]
        assert call_kwargs["markdown_text"] == ""

    @pytest.mark.asyncio
    async def test_update_plan_title_noop_when_not_active(self):
        client, session = self._make_session()
        # Don't start
        await session.update_plan_title("test")
        client.chat_appendStream.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_update_plan_title_swallows_errors(self):
        client, session = self._make_session()
        await session.start()
        client.chat_appendStream.side_effect = Exception("boom")

        # Should not raise
        await session.update_plan_title("test")


class TestAppendTaskWithOutputAndSources:
    """Tests for output/sources fields on task cards."""

    def _make_session(self):
        client = AsyncMock()
        client.chat_startStream.return_value = {"ok": True, "ts": "stream_ts"}
        return client, StreamSession(client, "C123", "ts123")

    @pytest.mark.asyncio
    async def test_append_task_with_output(self):
        client, session = self._make_session()
        await session.start()

        await session.append_task("t1", "Read file", "complete", output="Read 50 lines")

        chunk = client.chat_appendStream.call_args.kwargs["chunks"][0]
        assert chunk["output"] == "Read 50 lines"

    @pytest.mark.asyncio
    async def test_append_task_with_sources(self):
        client, session = self._make_session()
        await session.start()

        sources = [
            {
                "type": "url",
                "url": "https://github.com/org/repo/blob/main/file.py",
                "text": "repo/file.py",
            }
        ]
        await session.append_task("t1", "Read file", "complete", sources=sources)

        chunk = client.chat_appendStream.call_args.kwargs["chunks"][0]
        assert chunk["sources"] == sources

    @pytest.mark.asyncio
    async def test_append_task_omits_empty_output_and_sources(self):
        client, session = self._make_session()
        await session.start()

        await session.append_task("t1", "Search", "in_progress")

        chunk = client.chat_appendStream.call_args.kwargs["chunks"][0]
        assert "output" not in chunk
        assert "sources" not in chunk


class TestSectionTracking:
    """Tests for agent section/segment tracking and grouped final blocks."""

    def _make_session(self):
        client = AsyncMock()
        client.chat_startStream.return_value = {"ok": True, "ts": "stream_ts"}
        return client, StreamSession(client, "C123", "ts123")

    @pytest.mark.asyncio
    async def test_start_section_updates_section_name(self):
        client, session = self._make_session()
        await session.start()

        await session.start_section("confluence-navigator")

        assert session._current_section_name == "confluence-navigator"

    @pytest.mark.asyncio
    async def test_start_section_sends_plan_update(self):
        client, session = self._make_session()
        await session.start()

        await session.start_section("code-explorer")

        # Last call should be the plan_update for the new section
        call_kwargs = client.chat_appendStream.call_args.kwargs
        assert call_kwargs["chunks"] == [{"type": "plan_update", "title": "code-explorer"}]

    @pytest.mark.asyncio
    async def test_append_task_records_in_tools_segment(self):
        client, session = self._make_session()
        await session.start()

        await session.append_task("t1", "Searching...", "in_progress")

        tools_segs = [s for s in session._segments if s.kind.value == "tools"]
        assert len(tools_segs) == 1
        assert tools_segs[0].tasks[0]["task_id"] == "t1"
        assert tools_segs[0].tasks[0]["status"] == "in_progress"

    @pytest.mark.asyncio
    async def test_append_task_updates_in_place(self):
        """Same task_id should update existing entry, not create a new one."""
        client, session = self._make_session()
        await session.start()

        await session.append_task("t1", "Searching...", "in_progress")
        await session.append_task("t1", "Searched code", "complete", output="Found 5 results")

        tools_segs = [s for s in session._segments if s.kind.value == "tools"]
        assert len(tools_segs) == 1
        assert len(tools_segs[0].tasks) == 1
        assert tools_segs[0].tasks[0]["status"] == "complete"
        assert tools_segs[0].tasks[0]["output"] == "Found 5 results"

    @pytest.mark.asyncio
    async def test_append_task_records_in_correct_section(self):
        client, session = self._make_session()
        await session.start()

        await session.append_task("t1", "Main search", "complete")
        await session.start_section("sub-agent")
        await session.append_task("t2", "Sub search", "complete")

        tools_segs = [s for s in session._segments if s.kind.value == "tools"]
        assert len(tools_segs) == 2
        assert tools_segs[0].section_name == "Main Agent"
        assert tools_segs[0].tasks[0]["task_id"] == "t1"
        assert tools_segs[1].section_name == "sub-agent"
        assert tools_segs[1].tasks[0]["task_id"] == "t2"

    @pytest.mark.asyncio
    async def test_build_final_blocks_returns_plan_dicts(self):
        client, session = self._make_session()
        await session.start()

        await session.append_task("t1", "Searching code", "complete")
        await session.start_section("confluence-navigator")
        await session.append_task("t2", "Reading docs", "complete", output="Found info")

        blocks = session._build_final_blocks()

        # Two plan blocks with a divider between them = 3 total
        assert len(blocks) == 3
        assert blocks[0]["type"] == "plan"
        assert blocks[0]["title"] == {"type": "plain_text", "text": "Main Agent"}
        assert len(blocks[0]["tasks"]) == 1
        assert blocks[0]["tasks"][0]["task_id"] == "t1"
        assert blocks[1]["type"] == "divider"
        assert blocks[2]["type"] == "plan"
        assert blocks[2]["title"] == {"type": "plain_text", "text": "confluence-navigator"}
        assert len(blocks[2]["tasks"]) == 1
        assert blocks[2]["tasks"][0]["task_id"] == "t2"
        # Output should be wrapped in rich_text
        assert blocks[2]["tasks"][0]["output"]["type"] == "rich_text"

    @pytest.mark.asyncio
    async def test_build_final_blocks_skips_empty_sections(self):
        client, session = self._make_session()
        await session.start()

        # Main Agent has no tasks, sub-agent has one
        await session.start_section("sub-agent")
        await session.append_task("t1", "Search", "complete")

        blocks = session._build_final_blocks()

        assert len(blocks) == 1
        assert blocks[0]["title"]["text"] == "sub-agent"

    @pytest.mark.asyncio
    async def test_stop_passes_blocks_to_stop_stream(self):
        client, session = self._make_session()
        await session.start()

        await session.append_task("t1", "Searching", "complete")
        await session.stop()

        call_kwargs = client.chat_stopStream.call_args.kwargs
        assert "blocks" in call_kwargs
        assert len(call_kwargs["blocks"]) == 1
        assert call_kwargs["blocks"][0]["type"] == "plan"

    @pytest.mark.asyncio
    async def test_stop_no_blocks_when_no_tasks(self):
        client, session = self._make_session()
        await session.start()

        await session.stop()

        call_kwargs = client.chat_stopStream.call_args.kwargs
        assert "blocks" not in call_kwargs

    @pytest.mark.asyncio
    async def test_stop_does_not_appendstream_when_no_in_progress_tasks(self):
        """stop() skips the flush appendStream when no tasks are in_progress."""
        client, session = self._make_session()
        await session.start()

        await session.stop()

        # No flush needed — no in-progress tasks
        client.chat_appendStream.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_stop_flushes_in_progress_tasks_as_complete(self):
        """stop() must flush still-in-progress tasks to complete before stopStream."""
        client, session = self._make_session()
        await session.start()

        await session.append_task("t1", "Searching...", "in_progress")
        await session.stop()

        flush_chunks = client.chat_appendStream.call_args.kwargs["chunks"]
        task_chunk = next(c for c in flush_chunks if c.get("type") == "task_update")
        assert task_chunk["id"] == "t1"
        assert task_chunk["status"] == "complete"

    @pytest.mark.asyncio
    async def test_stop_does_not_flush_already_complete_tasks(self):
        """stop() should not add an extra appendStream call when all tasks are already complete."""
        client, session = self._make_session()
        await session.start()

        await session.append_task("t1", "Done", "complete")
        append_count_before_stop = client.chat_appendStream.await_count
        await session.stop()

        # stop() must not add another appendStream — nothing to flush
        assert client.chat_appendStream.await_count == append_count_before_stop

    @pytest.mark.asyncio
    async def test_default_start_mode_is_plan(self):
        client, session = self._make_session()
        await session.start()

        call_kwargs = client.chat_startStream.call_args.kwargs
        assert call_kwargs["task_display_mode"] == "plan"


class TestRichText:
    """Tests for _rich_text helper."""

    def test_rich_text_structure(self):
        from open_agent_tag.handlers.stream_manager import _rich_text

        result = _rich_text("hello world")
        assert result["type"] == "rich_text"
        assert len(result["elements"]) == 1
        section = result["elements"][0]
        assert section["type"] == "rich_text_section"
        assert section["elements"][0] == {"type": "text", "text": "hello world"}


class TestDetectPhase:
    """Tests for detect_phase() tool-to-phase mapping."""

    def test_search_tools(self):
        assert detect_phase("mcp__open_agent_tag__search_code") == "Searching codebase..."
        assert detect_phase("mcp__open_agent_tag__search_confluence") == "Searching codebase..."
        assert detect_phase("mcp__open_agent_tag__memory_search") == "Searching codebase..."

    def test_read_tools(self):
        assert detect_phase("mcp__open_agent_tag__read_file") == "Reading files..."
        assert detect_phase("mcp__open_agent_tag__list_files") == "Reading files..."
        assert detect_phase("mcp__open_agent_tag__read_confluence_page") == "Reading files..."
        assert detect_phase("mcp__open_agent_tag__get_pull_request") == "Reading files..."

    def test_write_tools(self):
        assert detect_phase("Write") == "Implementing changes..."
        assert detect_phase("Edit") == "Implementing changes..."
        assert detect_phase("Bash") == "Implementing changes..."

    def test_task_tool_includes_agent_type(self):
        assert (
            detect_phase("Task", {"subagent_type": "bug-detective"})
            == "Delegating to bug-detective..."
        )
        assert detect_phase("Task", {}) == "Delegating to subagent..."

    def test_unmapped_tool_returns_none(self):
        assert detect_phase("WebSearch") is None
        assert detect_phase("unknown_tool") is None
