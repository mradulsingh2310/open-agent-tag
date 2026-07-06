"""Test that SSE output from AISDKStreamFormatter matches the AI SDK v1 schema.

This catches format regressions that would silently kill the frontend stream.
The AI SDK uses z.strictObject() for validation — any extra/missing keys cause
the entire stream to throw and die.
"""

from __future__ import annotations

import json

import pytest

from open_agent_tag.agents.events import (
    Error,
    FileDiff,
    Result,
    StepFinish,
    StepStart,
    TextDelta,
    ToolEnd,
    ToolStart,
    Waiting,
)
from open_agent_tag.api.streaming import AISDKStreamFormatter


def _parse_sse_events(lines: list[str]) -> list[dict | str]:
    """Parse SSE lines into JSON objects or raw strings (for [DONE])."""
    events = []
    for line in lines:
        # Each line is "data: ...\n\n" or "id: N\ndata: ...\n\n"
        # Extract just the data part
        for part in line.strip().split("\n"):
            part = part.strip()
            if part.startswith("data: "):
                raw = part[6:]
                if raw == "[DONE]":
                    events.append("[DONE]")
                else:
                    events.append(json.loads(raw))
    return events


# AI SDK v1 schema: known fields per event type (strictObject = no extra keys)
_ALLOWED_KEYS = {
    "start": {"type", "messageId", "messageMetadata"},
    "finish": {"type", "finishReason", "messageMetadata"},
    "text-start": {"type", "id", "providerMetadata"},
    "text-delta": {"type", "id", "delta", "providerMetadata"},
    "text-end": {"type", "id", "providerMetadata"},
    "tool-input-start": {"type", "toolCallId", "toolName", "providerExecuted", "providerMetadata", "dynamic", "title"},
    "tool-input-available": {"type", "toolCallId", "toolName", "input", "providerExecuted", "providerMetadata", "dynamic", "title"},
    "tool-output-available": {"type", "toolCallId", "output", "providerExecuted", "dynamic", "preliminary"},
    "error": {"type", "errorText"},
    # data-* events: type + id? + data + transient?
}


def _validate_event(event: dict) -> None:
    """Validate an SSE event against AI SDK v1 strictObject schema."""
    evt_type = event.get("type", "")

    if evt_type.startswith("data-"):
        # Custom data events: only type, id?, data, transient? allowed
        allowed = {"type", "id", "data", "transient"}
        extra = set(event.keys()) - allowed
        assert not extra, f"data-* event '{evt_type}' has extra keys: {extra}. AI SDK strictObject will reject this."
        assert "data" in event, f"data-* event '{evt_type}' missing required 'data' field"
        return

    allowed = _ALLOWED_KEYS.get(evt_type)
    if allowed is None:
        pytest.fail(f"Unknown event type '{evt_type}' — not in AI SDK v1 schema")

    extra = set(event.keys()) - allowed
    assert not extra, f"Event '{evt_type}' has extra keys: {extra}. AI SDK strictObject will reject this."


def _validate_no_sse_id_field(lines: list[str]) -> None:
    """Verify no SSE 'id:' field is emitted (AI SDK parser doesn't support it)."""
    for line in lines:
        for part in line.strip().split("\n"):
            part = part.strip()
            assert not part.startswith("id:"), (
                f"SSE 'id:' field found: '{part}'. "
                "The AI SDK's EventSourceParserStream handles id: but the strict "
                "JSON schema validation may fail if the event body is affected."
            )


class TestSSEFormat:
    """Verify every event type produces AI SDK v1 compliant SSE."""

    def setup_method(self):
        self.formatter = AISDKStreamFormatter(message_id="test-msg-id")

    def test_format_start_no_conversation(self):
        lines = self.formatter.format_start()
        events = _parse_sse_events(lines)
        assert len(events) == 1
        _validate_event(events[0])
        assert events[0]["type"] == "start"
        _validate_no_sse_id_field(lines)

    def test_format_start_with_conversation(self):
        lines = self.formatter.format_start(conversation_id=12345)
        events = _parse_sse_events(lines)
        assert len(events) == 2
        for e in events:
            _validate_event(e)
        assert events[0]["type"] == "start"
        assert events[1]["type"] == "data-conversation-id"
        assert events[1]["data"]["conversationId"] == "12345"
        _validate_no_sse_id_field(lines)

    def test_text_delta(self):
        lines = self.formatter.format_event(TextDelta(text="Hello world"))
        events = _parse_sse_events(lines)
        # text-start + text-delta
        assert len(events) == 2
        for e in events:
            _validate_event(e)
        assert events[0]["type"] == "text-start"
        assert events[1]["type"] == "text-delta"
        assert events[1]["delta"] == "Hello world"
        _validate_no_sse_id_field(lines)

    def test_tool_start(self):
        lines = self.formatter.format_event(
            ToolStart(call_id="tc1", tool_name="Read", tool_input={"path": "/tmp/x"})
        )
        events = _parse_sse_events(lines)
        assert len(events) == 2
        for e in events:
            _validate_event(e)
        assert events[0]["type"] == "tool-input-start"
        assert events[1]["type"] == "tool-input-available"
        _validate_no_sse_id_field(lines)

    def test_tool_end(self):
        lines = self.formatter.format_event(
            ToolEnd(call_id="tc1", tool_name="Read", tool_input={}, output="file contents")
        )
        events = _parse_sse_events(lines)
        assert len(events) == 1
        _validate_event(events[0])
        assert events[0]["type"] == "tool-output-available"
        _validate_no_sse_id_field(lines)

    def test_step_start(self):
        lines = self.formatter.format_event(StepStart(step_number=1))
        events = _parse_sse_events(lines)
        assert len(events) == 1
        _validate_event(events[0])
        assert events[0]["type"] == "data-step-start"
        _validate_no_sse_id_field(lines)

    def test_step_finish(self):
        lines = self.formatter.format_event(
            StepFinish(step_number=1, reason="end_turn", model="claude-sonnet-4-6", cost_usd=0.01)
        )
        events = _parse_sse_events(lines)
        assert len(events) == 1
        _validate_event(events[0])
        assert events[0]["type"] == "data-step-finish"
        _validate_no_sse_id_field(lines)

    def test_result(self):
        lines = self.formatter.format_event(
            Result(total_cost_usd=0.05, last_model="claude-sonnet-4-6", round_count=3)
        )
        events = _parse_sse_events(lines)
        # close text block (none open) + data-result + finish + [DONE]
        json_events = [e for e in events if isinstance(e, dict)]
        assert any(e["type"] == "data-result" for e in json_events)
        assert any(e["type"] == "finish" for e in json_events)
        assert "[DONE]" in events
        for e in json_events:
            _validate_event(e)
        _validate_no_sse_id_field(lines)

    def test_error_non_recoverable(self):
        lines = self.formatter.format_event(Error(message="fatal error", recoverable=False))
        events = _parse_sse_events(lines)
        json_events = [e for e in events if isinstance(e, dict)]
        assert any(e["type"] == "error" for e in json_events)
        assert "[DONE]" in events
        for e in json_events:
            _validate_event(e)
        _validate_no_sse_id_field(lines)

    def test_error_recoverable(self):
        lines = self.formatter.format_event(Error(message="transient", recoverable=True))
        events = _parse_sse_events(lines)
        json_events = [e for e in events if isinstance(e, dict)]
        assert any(e["type"] == "data-recoverable-error" for e in json_events)
        assert any(e["type"] == "finish" for e in json_events)
        assert "[DONE]" in events
        for e in json_events:
            _validate_event(e)
        _validate_no_sse_id_field(lines)

    def test_waiting(self):
        lines = self.formatter.format_event(
            Waiting(reason="retrying", retry_after_seconds=5, attempt=2, max_attempts=5)
        )
        events = _parse_sse_events(lines)
        assert len(events) == 1
        _validate_event(events[0])
        assert events[0]["type"] == "data-waiting"
        _validate_no_sse_id_field(lines)

    def test_file_diff(self):
        lines = self.formatter.format_event(
            FileDiff(path="/tmp/x.py", status="modified", additions=5, deletions=2)
        )
        events = _parse_sse_events(lines)
        assert len(events) == 1
        _validate_event(events[0])
        assert events[0]["type"] == "data-file-diff"
        _validate_no_sse_id_field(lines)

    def test_sequence_counter_increments(self):
        """Verify internal seq counter increments without emitting id: in SSE."""
        f = AISDKStreamFormatter()
        assert f.event_seq == 0
        f.format_start(conversation_id=1)
        assert f.event_seq == 2  # start + data-conversation-id
        f.format_event(TextDelta(text="hi"))
        assert f.event_seq == 4  # text-start + text-delta

    def test_full_stream_all_events_valid(self):
        """Simulate a complete stream and validate every event."""
        f = AISDKStreamFormatter()
        all_lines = []

        all_lines.extend(f.format_start(conversation_id=99))
        all_lines.extend(f.format_event(StepStart(step_number=1)))
        all_lines.extend(f.format_event(TextDelta(text="Let me check")))
        all_lines.extend(f.format_event(
            ToolStart(call_id="t1", tool_name="Read", tool_input={"path": "/x"})
        ))
        all_lines.extend(f.format_event(
            ToolEnd(call_id="t1", tool_name="Read", tool_input={}, output="contents")
        ))
        all_lines.extend(f.format_event(TextDelta(text=" Done!")))
        all_lines.extend(f.format_event(
            StepFinish(step_number=1, reason="end_turn", model="test", cost_usd=0.01)
        ))
        all_lines.extend(f.format_event(
            Result(total_cost_usd=0.05, last_model="test", round_count=1)
        ))

        events = _parse_sse_events(all_lines)
        json_events = [e for e in events if isinstance(e, dict)]

        for e in json_events:
            _validate_event(e)
        _validate_no_sse_id_field(all_lines)

        # Verify stream ends correctly
        assert events[-1] == "[DONE]"
