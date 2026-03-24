"""Typed event models for the transport-agnostic agent runner.

The runner is an async generator that yields these events. Consumers
(Slack handler, API SSE handler, tests) iterate and handle each event
according to their transport.

Design principles:
- All events are Pydantic models — serializable, type-safe, pattern-matchable.
- Every event has a `type` discriminator field for easy routing.
- No Slack, HTTP, or DB imports anywhere in this module.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel


class RunnerEventType(str, Enum):
    TEXT_DELTA = "text_delta"
    TOOL_START = "tool_start"
    TOOL_END = "tool_end"
    SUBAGENT_SPAWN = "subagent_spawn"
    AGENT_STATUS = "agent_status"
    FILE_DIFF = "file_diff"
    STEP_START = "step_start"
    STEP_FINISH = "step_finish"
    RESULT = "result"
    ERROR = "error"
    WAITING = "waiting"


class RunnerEvent(BaseModel):
    """Base class for all runner events."""

    type: RunnerEventType


class TextDelta(RunnerEvent):
    """A chunk of assistant text output."""

    type: RunnerEventType = RunnerEventType.TEXT_DELTA
    text: str
    # Which subagent produced this text (empty string = main agent)
    subagent_name: str = ""


class ToolStart(RunnerEvent):
    """A tool call has started."""

    type: RunnerEventType = RunnerEventType.TOOL_START
    call_id: str
    tool_name: str
    tool_input: dict[str, Any]
    # Which subagent invoked the tool (empty string = main agent)
    subagent_name: str = ""
    # call_id of the parent Task tool (for grouping under inline agent cards)
    subagent_call_id: str = ""


class ToolEnd(RunnerEvent):
    """A tool call has completed (via PostToolUse hook)."""

    type: RunnerEventType = RunnerEventType.TOOL_END
    call_id: str
    tool_name: str
    tool_input: dict[str, Any]
    output: str | None = None
    is_error: bool = False
    # Which subagent invoked the tool (empty string = main agent)
    subagent_name: str = ""
    # call_id of the parent Task tool (for grouping under inline agent cards)
    subagent_call_id: str = ""


class SubagentSpawn(RunnerEvent):
    """A Task tool call that spawns a subagent."""

    type: RunnerEventType = RunnerEventType.SUBAGENT_SPAWN
    call_id: str
    agent_type: str
    task_description: str = ""


class AgentStatus(RunnerEvent):
    """A subagent's lifecycle status has changed.

    Emitted when a subagent transitions between states. Only emitted on
    actual state changes (deduplicated by the runner).
    """

    type: RunnerEventType = RunnerEventType.AGENT_STATUS
    agent_id: str  # tool_use_id of the Task call
    agent_name: str  # agent type (e.g. "explore", "code")
    status: str  # "started" | "thinking" | "tool_calling" | "done" | "error"
    progress: str | None = None
    current_tool: str | None = None


class FileDiff(RunnerEvent):
    """A file was modified by a tool call (Write, Edit, MultiEdit).

    Derived from ToolEnd events for file-modifying tools. For Edit tools,
    hunks are constructed from old_string/new_string. For Write tools,
    only path and status are provided.
    """

    type: RunnerEventType = RunnerEventType.FILE_DIFF
    path: str
    status: str  # "created" | "modified" | "deleted"
    language: str | None = None
    hunks: list[dict[str, Any]] | None = None
    additions: int = 0
    deletions: int = 0


class StepStart(RunnerEvent):
    """An API turn (step) has started.

    Emitted at the beginning of each AssistantMessage from the SDK.
    The snapshot field contains a shadow git tree hash capturing the
    working tree state before the step executes.
    """

    type: RunnerEventType = RunnerEventType.STEP_START
    step_number: int
    snapshot: str | None = None  # Shadow git tree hash


class StepFinish(RunnerEvent):
    """An API turn (step) has completed.

    Emitted when the next AssistantMessage/ResultMessage arrives (delayed).
    Contains per-turn token usage, cost, and the stop reason.
    """

    type: RunnerEventType = RunnerEventType.STEP_FINISH
    step_number: int
    reason: str = ""  # "end_turn" | "tool_use" | "max_tokens"
    snapshot: str | None = None  # Shadow git tree hash after step
    model: str = "unknown"
    cost_usd: float = 0.0
    tokens_input: int = 0
    tokens_output: int = 0
    tokens_cache_read: int = 0
    tokens_cache_write: int = 0
    files_changed: list[str] = []  # Paths from snapshot.patch()


class Result(RunnerEvent):
    """The agent run has completed successfully.

    Contains final usage/cost data captured from the ResultMessage.
    """

    type: RunnerEventType = RunnerEventType.RESULT
    sdk_session_id: str | None = None
    context_tokens: int = 0
    total_cost_usd: float = 0.0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    round_count: int = 0
    last_model: str = "unknown"
    # Raw usage dict from the last assistant message
    usage: dict[str, Any] | None = None
    # Per-model token/cost breakdown: {model: {input_tokens, output_tokens, cost_usd, calls}}
    model_breakdown: dict[str, dict[str, Any]] = {}
    # Formatted HUD text (context %, cost, turns) — pre-built for convenience
    hud_text: str = ""


class Error(RunnerEvent):
    """The agent run hit a non-recoverable error (after all retries exhausted)."""

    type: RunnerEventType = RunnerEventType.ERROR
    message: str
    # True if the caller may retry (e.g. CLIConnectionError that has been evicted)
    recoverable: bool = False


class Waiting(RunnerEvent):
    """The agent is waiting before retrying a transient failure.

    Emitted before each retry sleep so the frontend can show status
    (e.g. "Retrying... attempt 2/5").
    """

    type: RunnerEventType = RunnerEventType.WAITING
    reason: str  # "rate_limited" | "reconnecting" | "retrying"
    retry_after_seconds: int = 0
    attempt: int = 0
    max_attempts: int = 0
