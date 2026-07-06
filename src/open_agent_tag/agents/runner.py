"""Transport-agnostic agent runner.

Yields typed RunnerEvent instances as an async generator. Consumers
(Slack handler, API SSE endpoint, tests) iterate and handle events
according to their transport.

The runner owns:
  - SDK session lifecycle (create/resume via SDKSessionManager)
  - Sending the user query to the SDK
  - Iterating receive_response() and transforming SDK messages into events
  - Retry logic for CLIConnectionError / CLIJSONDecodeError
  - Cost tracking + HUD text generation

The runner does NOT own:
  - Slack client / API responses / StreamSession
  - Database persistence
  - Streaming format (SSE, WebSocket, etc.)
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, AsyncGenerator

import structlog
from claude_agent_sdk import ClaudeAgentOptions, CLIConnectionError, CLIJSONDecodeError
from claude_agent_sdk._errors import ProcessError
from claude_agent_sdk.types import (
    AssistantMessage,
    ResultMessage,
    TextBlock,
    ThinkingBlock,
    ToolUseBlock,
)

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
    Waiting,
)
from open_agent_tag.agents.sdk_hooks import build_hooks, format_tool_status
from open_agent_tag.agents.sdk_session import SDKSession, SDKSessionManager
from open_agent_tag.common.config import Settings
from open_agent_tag.common.cost import CostTracker
from open_agent_tag.common.flags import MessageFlags
from open_agent_tag.common.formatting.hud import format_context_hud
from open_agent_tag.common.llm_settings import (
    MODEL_ALIASES,
    build_model_env,
    get_context_window_size,
)
from open_agent_tag.db.models.enums import MessageRole, MessageType
from open_agent_tag.db.repositories.message_repo import MessageRepository
from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore
from open_agent_tag.prompts.builder import (
    build_system_prompt,
    get_plan_mode_prefix,
    get_plan_review_prompt,
)
from open_agent_tag.services.snapshot import SnapshotService
from open_agent_tag.services.worktree import WorktreeManager

log = structlog.get_logger("open_agent_tag.runner")

_MODEL_ALIASES = MODEL_ALIASES
_AGENT_BACKOFF_BASE = 2.0
_AGENT_BACKOFF_CAP = 30  # max seconds between retries


def _get_max_retries(elapsed_seconds: float) -> int:
    """Dynamic retry budget based on session duration.

    Long-running sessions get more retries because there's more
    accumulated work worth protecting.
    """
    if elapsed_seconds > 7200:  # 2+ hours
        return 8
    if elapsed_seconds > 1800:  # 30+ min
        return 5
    return 3


# ---------------------------------------------------------------------------
# Pure helpers (no side effects, no Slack)
# ---------------------------------------------------------------------------


def _serialize_tool_output(tool_response: Any) -> str | None:
    """Serialize tool output to a clean text string for the frontend.

    Extracts readable text from Claude SDK content block format.
    No truncation — the frontend handles display/collapse of long outputs.
    """
    if tool_response is None:
        return None

    if isinstance(tool_response, str):
        return tool_response

    # Content block list: [{"type": "text", "text": "..."}]
    if isinstance(tool_response, list):
        texts = [
            block.get("text", "")
            for block in tool_response
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        if texts:
            return "\n".join(texts)

    # Dict with content array: {"content": [{"type": "text", "text": "..."}]}
    if isinstance(tool_response, dict):
        content = tool_response.get("content")
        if isinstance(content, list):
            texts = [
                block.get("text", "")
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            if texts:
                return "\n".join(texts)

    # Fallback: JSON serialize (not Python repr)
    import json
    try:
        return json.dumps(tool_response, default=str)
    except (TypeError, ValueError):
        return str(tool_response)


def resolve_model(flags: MessageFlags, config: Settings) -> str:
    """Resolve the model to use based on flags and config."""
    if flags.model:
        # Short alias (e.g. "sonnet" → "claude-sonnet-4-6")
        if flags.model in _MODEL_ALIASES:
            return _MODEL_ALIASES[flags.model]
        # Already a full model ID (e.g. "claude-sonnet-4-6") or proxy model with "/"
        if flags.model.startswith("claude-") or "/" in flags.model:
            return flags.model
        return config.claude_model
    return config.claude_model


def build_options(
    flags: MessageFlags,
    config: Settings,
    session_holder: list[SDKSession | None],
    mcp_server: Any,
    start_time: float,
    worktree_root: str | None = None,
    repo_manager: Any = None,
    can_code: bool = True,
    *,
    set_status: Any | None = None,
    tool_end_queue: asyncio.Queue[ToolEnd] | None = None,
    cwd_override: str | None = None,
    thread_ts: str | None = None,
    is_web: bool = False,
) -> ClaudeAgentOptions:
    """Build ClaudeAgentOptions for a new SDK session.

    This is transport-agnostic: `set_status` is optional (Slack passes it,
    API doesn't). `tool_end_queue` captures PostToolUse events for the runner
    to yield as ToolEnd events.
    """
    from claude_agent_sdk.types import SandboxSettings

    from open_agent_tag.agents.definitions import ALL_SUB_AGENTS

    model = resolve_model(flags, config)
    system_prompt = build_system_prompt(config, is_web=is_web)

    hooks = build_hooks(
        set_status=set_status,
        session_holder=session_holder,
        start_time=start_time,
        lsp_enabled=config.lsp_enabled and bool(config.lsp_plugin_dirs),
        repo_manager=repo_manager,
        can_code=can_code,
    )

    # Inject tool start/end bridge hooks if queue provided
    if tool_end_queue is not None:
        _inject_tool_start_hook(hooks, tool_end_queue)
        _inject_tool_end_hook(hooks, tool_end_queue)

    # Resolve CWD
    cwd: str | None = cwd_override
    add_dirs: list[str] = []
    if cwd is None and worktree_root and not flags.plan_mode:
        if can_code and thread_ts:
            task_dir = os.path.join(worktree_root, thread_ts)
            os.makedirs(task_dir, exist_ok=True)
            cwd = task_dir
            add_dirs.append(os.path.join(worktree_root, os.pardir, "repos"))
        else:
            repos_dir = os.path.join(worktree_root, os.pardir, "repos")
            cwd = repos_dir
    elif cwd is None and worktree_root and flags.plan_mode:
        repos_dir = os.path.join(worktree_root, os.pardir, "repos")
        cwd = repos_dir

    sandbox: SandboxSettings | None = None
    if config.sandbox_enabled:
        sandbox = SandboxSettings(
            enabled=True,
            autoAllowBashIfSandboxed=True,
            excludedCommands=config.sandbox_excluded_commands,
            allowUnsandboxedCommands=False,
            enableWeakerNestedSandbox=True,
        )

    # Build allowed tools list
    allowed = [
        "mcp__open_agent_tag__*",
        "Read",
        "Write",
        "Edit",
        "Bash",
        "Glob",
        "Grep",
        "Task",
        "WebSearch",
        "WebFetch",
        "Skill",
    ]

    if not can_code:
        coding_tools = {"Write", "Edit", "Bash"}
        allowed = [t for t in allowed if t not in coding_tools]

    plugins = []
    env: dict[str, str] = {}
    if config.lsp_enabled and config.lsp_plugin_dirs:
        allowed.append("LSP")
        plugins = [{"type": "local", "path": p} for p in config.lsp_plugin_dirs]
        env["ENABLE_LSP_TOOL"] = "1"

    env["ENABLE_MCP_LARGE_OUTPUT_FILES"] = "1"

    # Prevent "cannot launch inside another Claude Code session" error
    # when Open Agent Tag is started from within a Claude Code session
    env["CLAUDECODE"] = ""

    model = resolve_model(flags, config)
    model_env = build_model_env(model, config.proxy_port)
    env.update(model_env)

    # Pass thinking configuration to the Claude agent
    if flags.thinking:
        env["CLAUDE_THINKING_ENABLED"] = "1"
    if flags.thinking_budget:
        budget_map = {"low": "low", "medium": "medium", "high": "high"}
        env["CLAUDE_THINKING_BUDGET"] = budget_map.get(flags.thinking_budget, "medium")

    return ClaudeAgentOptions(
        mcp_servers={"open_agent_tag": mcp_server},
        allowed_tools=allowed,
        disallowed_tools=["AskUserQuestion"],
        permission_mode="bypassPermissions",
        model=model,
        system_prompt=system_prompt,
        hooks=hooks,
        agents=ALL_SUB_AGENTS,
        cwd=cwd,
        sandbox=sandbox,
        add_dirs=add_dirs,
        plugins=plugins,
        env=env,
        setting_sources=["project"],
        max_buffer_size=10_000_000,
    )


def _inject_tool_start_hook(
    hooks: dict[str, list],
    queue: asyncio.Queue[RunnerEvent],
) -> None:
    """Add a PreToolUse hook that puts ToolStart events into the queue.

    This bridges the SDK hook system into the async-generator event stream.
    Also emits SSE immediately via ContextVar callback for real-time streaming.
    """
    from claude_agent_sdk import HookMatcher
    from claude_agent_sdk.types import HookContext, HookInput, HookJSONOutput

    from open_agent_tag.common.sse_emitter import current_tool_emitter

    async def _tool_start_hook(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        if not tool_use_id:
            return {}

        from open_agent_tag.common.context import current_subagent, current_subagent_call_id

        subagent = current_subagent.get(None) or ""
        subagent_cid = current_subagent_call_id.get(None) or ""

        event = ToolStart(
            call_id=tool_use_id,
            tool_name=input_data.get("tool_name", ""),
            tool_input=input_data.get("tool_input", {}),
            subagent_name=subagent,
            subagent_call_id=subagent_cid,
        )

        emitter = current_tool_emitter.get()
        await emitter(event)

        queue.put_nowait(event)
        return {}

    if "PreToolUse" in hooks:
        existing_matcher = hooks["PreToolUse"][0]
        existing_matcher.hooks.append(_tool_start_hook)
    else:
        hooks["PreToolUse"] = [HookMatcher(hooks=[_tool_start_hook])]


def _inject_tool_end_hook(
    hooks: dict[str, list],
    queue: asyncio.Queue[RunnerEvent],
) -> None:
    """Add a PostToolUse hook that puts ToolEnd events into the queue.

    This bridges the SDK hook system into the async-generator event stream.
    Also emits SSE immediately via ContextVar callback for real-time streaming.
    """
    from claude_agent_sdk import HookMatcher
    from claude_agent_sdk.types import HookContext, HookInput, HookJSONOutput

    from open_agent_tag.agents.sdk_hooks import _unwrap_call_tool, format_tool_status
    from open_agent_tag.common.sse_emitter import current_tool_emitter

    async def _tool_end_hook(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        if not tool_use_id:
            return {}

        tool_name = input_data.get("tool_name", "")
        tool_input = input_data.get("tool_input", {})
        tool_response = input_data.get("tool_response")
        is_error = input_data.get("is_error", False)

        if (
            not is_error
            and isinstance(tool_response, str)
            and (tool_response.startswith("Error:") or tool_response.startswith("Error "))
        ):
            is_error = True

        from open_agent_tag.common.context import current_subagent, current_subagent_call_id

        subagent = current_subagent.get(None) or ""
        subagent_cid = current_subagent_call_id.get(None) or ""

        event = ToolEnd(
            call_id=tool_use_id,
            tool_name=tool_name,
            tool_input=tool_input,
            output=_serialize_tool_output(tool_response),
            is_error=is_error,
            subagent_name=subagent,
            subagent_call_id=subagent_cid,
        )

        # Emit SSE immediately via ContextVar callback (web only)
        emitter = current_tool_emitter.get()
        await emitter(event)

        queue.put_nowait(event)
        return {}

    if "PostToolUse" in hooks:
        existing_matcher = hooks["PostToolUse"][0]
        existing_matcher.hooks.append(_tool_end_hook)
    else:
        hooks["PostToolUse"] = [HookMatcher(hooks=[_tool_end_hook])]


def _inject_subagent_stop_hook(
    hooks: dict[str, list],
    queue: asyncio.Queue[RunnerEvent],
    subagent_map: dict[str, str],
) -> None:
    """Add a SubagentStop hook that enqueues AgentStatus(done) events."""
    from claude_agent_sdk import HookMatcher
    from claude_agent_sdk.types import HookContext, HookInput, HookJSONOutput

    async def _subagent_stop_hook(
        input_data: HookInput,
        tool_use_id: str | None,
        context: HookContext,
    ) -> HookJSONOutput:
        agent_id = tool_use_id or ""
        agent_name = subagent_map.get(agent_id, "subagent")
        event = AgentStatus(
            agent_id=agent_id,
            agent_name=agent_name,
            status="done",
        )
        queue.put_nowait(event)
        return {}

    if "SubagentStop" in hooks:
        hooks["SubagentStop"][0].hooks.append(_subagent_stop_hook)
    else:
        hooks["SubagentStop"] = [HookMatcher(hooks=[_subagent_stop_hook])]


# ---------------------------------------------------------------------------
# Conversation history fallback for fresh sessions
# ---------------------------------------------------------------------------


async def _load_conversation_context(
    session_factory,
    conversation_id: int,
    limit: int = 20,
) -> str:
    """Load recent TEXT messages from DB and format as conversation context.

    Used when a session cannot be resumed (stale sdk_session_id) so the
    agent still has prior conversation history.
    """
    async with session_factory() as db_session:
        repo = MessageRepository(db_session)
        messages = await repo.get_conversation_history(conversation_id, limit=limit)

    # Filter to text-only messages
    text_msgs = [m for m in messages if m.type == MessageType.TEXT and m.text]
    if not text_msgs:
        return ""

    parts: list[str] = []
    for msg in text_msgs:
        role = "User" if msg.role == MessageRole.USER else "Assistant"
        parts.append(f"{role}: {msg.text}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Core runner — async generator
# ---------------------------------------------------------------------------


async def run_agent(
    *,
    user_query: str,
    flags: MessageFlags,
    config: Settings,
    sdk_manager: SDKSessionManager,
    mcp_server: Any,
    worktree_root: str | None = None,
    worktree_manager: WorktreeManager | None = None,
    is_proceed: bool = False,
    is_regenerate: bool = False,
    repo_manager: Any = None,
    can_code: bool = True,
    session_store: PostgresSessionStore | None = None,
    session_id: str | None = None,
    conversation_id: int | None = None,
    set_status: Any | None = None,
    is_web: bool = False,
    file_parts: list[dict] | None = None,
) -> AsyncGenerator[RunnerEvent, None]:
    """Transport-agnostic agent runner.

    Yields typed RunnerEvent instances as the agent processes the request.
    Handles retry logic, session lifecycle, and cost tracking.

    Args:
        user_query: The user's message text.
        flags: Parsed message flags (--plan, --model, etc.).
        config: Application settings.
        sdk_manager: SDK session manager.
        mcp_server: The MCP server instance.
        worktree_root: Base directory for worktrees.
        worktree_manager: Optional worktree manager.
        is_proceed: True when proceeding from plan mode to implementation.
        is_regenerate: True when regenerating a response (forces fresh session).
        repo_manager: Optional repo manager for CLAUDE.md loading.
        can_code: Whether the user can use coding tools.
        session_store: Optional persistent session store (PostgreSQL-backed).
        session_id: Session key (thread_ts for Slack, str(conversation_id) for API).
        conversation_id: Conversation snowflake ID (always set for both transports).
        set_status: Optional async callback for setting status (Slack-specific).
        is_web: If True, this is a web/API session (affects resume lookup).
    """
    if not session_id:
        session_id = f"api_{int(time.time() * 1000)}"

    log.info(
        "run_agent.start",
        session_id=session_id,
        model=flags.model or "default",
        plan_mode=flags.plan_mode,
        is_proceed=is_proceed,
        can_code=can_code,
        query_len=len(user_query),
    )

    start_time = time.monotonic()
    tracker = CostTracker(f"sdk_session_{session_id}")
    tracker.set_phase("agent")

    session_holder: list[SDKSession | None] = [None]
    hook_event_queue: asyncio.Queue[RunnerEvent] = asyncio.Queue()

    max_retries = _get_max_retries(time.monotonic() - start_time)

    for attempt in range(max_retries + 1):
        # Recalculate max_retries each iteration — session may have become
        # longer since the loop started (e.g. 29 min → 31 min mid-retry).
        max_retries = _get_max_retries(time.monotonic() - start_time)

        try:
            async for event in _run_single_attempt(
                user_query=user_query,
                flags=flags,
                config=config,
                sdk_manager=sdk_manager,
                mcp_server=mcp_server,
                session_holder=session_holder,
                hook_event_queue=hook_event_queue,
                tracker=tracker,
                start_time=start_time,
                worktree_root=worktree_root,
                worktree_manager=worktree_manager,
                is_proceed=is_proceed,
                is_regenerate=is_regenerate,
                repo_manager=repo_manager,
                can_code=can_code,
                session_store=session_store,
                session_id=session_id,
                conversation_id=conversation_id,
                set_status=set_status,
                is_web=is_web,
                file_parts=file_parts,
            ):
                yield event
            # Success — no more retries
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            log.info(
                "run_agent.complete",
                session_id=session_id,
                duration_ms=elapsed_ms,
                attempts=attempt + 1,
            )
            return

        except asyncio.CancelledError:
            log.info("run_agent.cancelled", session_id=session_id)
            raise

        except CLIJSONDecodeError as exc:
            log.warning(
                "run_agent.buffer_exceeded",
                session_id=session_id,
                attempt=attempt,
                error=str(exc),
            )
            session = session_holder[0]
            if session:
                try:
                    await session.client.query(
                        "Your previous response exceeded the maximum message buffer size. "
                        "Please retry with a shorter response. If a tool returned a large "
                        "result, summarize the key findings instead of including the full output."
                    )
                    async for event in _iter_response(session, {}, flags, tracker, hook_event_queue):
                        yield event
                    return  # buffer recovery succeeded — don't re-send user query
                except CLIConnectionError:
                    log.warning(
                        "run_agent.buffer_recovery_subprocess_died",
                        session_id=session_id,
                    )
                    await sdk_manager.evict_dead(session_id)
                except Exception:
                    log.exception("run_agent.buffer_recovery_failed")

            if attempt >= max_retries:
                yield Error(
                    message="Sorry, I hit an error while processing your request. Please try again.",
                    recoverable=True,
                )
                return
            delay = min(_AGENT_BACKOFF_BASE ** attempt, _AGENT_BACKOFF_CAP)
            yield Waiting(
                reason="retrying",
                retry_after_seconds=int(delay),
                attempt=attempt + 1,
                max_attempts=max_retries,
            )
            await asyncio.sleep(delay)

        except (CLIConnectionError, ProcessError) as exc:
            log.warning(
                "run_agent.dead_subprocess",
                session_id=session_id,
                attempt=attempt,
                error_type=type(exc).__name__,
            )
            await sdk_manager.evict_dead(session_id)

            if attempt >= max_retries:
                yield Error(
                    message="Sorry, I hit an error while processing your request. Please try again.",
                    recoverable=True,
                )
                return
            delay = min(_AGENT_BACKOFF_BASE ** attempt, _AGENT_BACKOFF_CAP)
            yield Waiting(
                reason="reconnecting",
                retry_after_seconds=int(delay),
                attempt=attempt + 1,
                max_attempts=max_retries,
            )
            await asyncio.sleep(delay)

        except Exception:
            log.exception(
                "run_agent.failed",
                session_id=session_id,
                attempt=attempt,
            )
            await sdk_manager.evict_dead(session_id)
            if attempt >= max_retries:
                yield Error(
                    message="Sorry, I hit an error while processing your request. Please try again.",
                    recoverable=False,
                )
                return
            delay = min(_AGENT_BACKOFF_BASE ** attempt, _AGENT_BACKOFF_CAP)
            yield Waiting(
                reason="retrying",
                retry_after_seconds=int(delay),
                attempt=attempt + 1,
                max_attempts=max_retries,
            )
            await asyncio.sleep(delay)


async def _run_single_attempt(
    *,
    user_query: str,
    flags: MessageFlags,
    config: Settings,
    sdk_manager: SDKSessionManager,
    mcp_server: Any,
    session_holder: list[SDKSession | None],
    hook_event_queue: asyncio.Queue[RunnerEvent],
    tracker: CostTracker,
    start_time: float,
    worktree_root: str | None,
    worktree_manager: WorktreeManager | None,
    is_proceed: bool,
    is_regenerate: bool = False,
    repo_manager: Any,
    can_code: bool,
    session_store: PostgresSessionStore | None,
    session_id: str,
    conversation_id: int | None,
    set_status: Any | None,
    is_web: bool = False,
    file_parts: list[dict] | None = None,
) -> AsyncGenerator[RunnerEvent, None]:
    """Execute a single attempt of the agent run. Yields events.

    Raises CLIConnectionError, CLIJSONDecodeError, or other exceptions
    on failure — the caller handles retries.
    """

    # ----- Session creation -----
    def options_factory():
        return build_options(
            flags,
            config,
            session_holder,
            mcp_server,
            start_time,
            worktree_root,
            repo_manager,
            can_code,
            set_status=set_status,
            tool_end_queue=hook_event_queue,
            thread_ts=session_id,
            is_web=is_web,
        )

    if is_proceed and worktree_root and worktree_manager:
        if can_code:
            prev_worktree = sdk_manager.get_worktree_for_thread(session_id)
            if prev_worktree:
                wt_path = await worktree_manager.create_from_worktree(
                    task_id=session_id,
                    repo=os.path.basename(prev_worktree),
                    source_worktree=prev_worktree,
                )
            else:
                repos_dir = os.path.join(worktree_root, os.pardir, "repos")
                repos = (
                    [
                        d
                        for d in os.listdir(repos_dir)
                        if os.path.isdir(os.path.join(repos_dir, d)) and not d.startswith(".")
                    ]
                    if os.path.isdir(repos_dir)
                    else []
                )
                repo_name = repos[0] if repos else "default"
                wt_path = await worktree_manager.create_worktree(
                    task_id=session_id,
                    repo=repo_name,
                )
        else:
            wt_path = None

        proceed_worktree_root = worktree_root if can_code else None

        def proceed_options_factory():
            return build_options(
                flags,
                config,
                session_holder,
                mcp_server,
                start_time,
                proceed_worktree_root,
                repo_manager,
                can_code,
                set_status=set_status,
                tool_end_queue=tool_end_queue,
                thread_ts=session_id,
                is_web=is_web,
                )

        session = await sdk_manager.create_fresh_session(
            session_id,
            flags,
            proceed_options_factory,
            is_proceed=True,
            cost_tracker=tracker,
            model_pricing=config.model_pricing,
            can_code=can_code,
        )
        if can_code and wt_path:
            session.worktree_path = wt_path
            sdk_manager.record_worktree(session_id, wt_path)
    elif is_regenerate:
        # Regenerate always uses a fresh session — the caller already builds
        # conversation context (up to the branch point) into the query, so
        # resuming the parent session's transcript would add conflicting history.
        session = await sdk_manager.create_fresh_session(
            session_id,
            flags,
            options_factory,
            cost_tracker=tracker,
            model_pricing=config.model_pricing,
            can_code=can_code,
        )
    else:
        session = await sdk_manager.get_or_create(
            session_id,
            flags,
            options_factory,
            cost_tracker=tracker,
            model_pricing=config.model_pricing,
            can_code=can_code,
            is_web=is_web,
        )

        if can_code and worktree_root and not flags.plan_mode:
            task_dir = os.path.join(worktree_root, session_id)
            session.worktree_path = task_dir
            sdk_manager.record_worktree(session_id, task_dir)

        # ----- Write approved plan to worktree -----
        if flags.plan_text and session.worktree_path:
            try:
                plan_dir = os.path.join(session.worktree_path, ".claude", "plans")
                os.makedirs(plan_dir, exist_ok=True)
                plan_path = os.path.join(plan_dir, "plan.md")
                with open(plan_path, "w") as f:
                    f.write(flags.plan_text)
                log.info("run_agent.plan_saved", path=plan_path)
            except Exception:
                log.warning("run_agent.plan_save_failed", exc_info=True)

    session_holder[0] = session

    # ----- Inject SubagentStop hook for AgentStatus(done) -----
    subagent_map: dict[str, str] = {}
    _inject_subagent_stop_hook(
        session.client.options.hooks if hasattr(session.client, "options") else {},
        hook_event_queue,
        subagent_map,
    )

    # ----- Snapshot service for step boundaries -----
    snapshot_svc: SnapshotService | None = None
    if session.worktree_path and os.path.isdir(session.worktree_path):
        snapshot_svc = SnapshotService(session.worktree_path)

    # ----- Build query text -----
    query_to_send = user_query
    if flags.plan_text and not flags.plan_mode:
        # Approved plan — prepend reference to saved plan file
        query_to_send = (
            "The approved plan is saved at .claude/plans/plan.md. "
            "Read it and implement all items. After completion, "
            "I'll review your implementation against the plan.\n\n"
            + user_query
        )
    elif flags.plan_mode and session.plan_mode:
        query_to_send = get_plan_mode_prefix() + "\n\n" + user_query

    # ----- History fallback for fresh web sessions -----
    if (
        is_web
        and not session.sdk_session_id
        and conversation_id
        and session_store
    ):
        history = await _load_conversation_context(
            session_store._session_factory, conversation_id
        )
        if history:
            query_to_send = (
                f"<conversation_history>\n{history}\n</conversation_history>"
                f"\n\n{query_to_send}"
            )
            log.info(
                "run_agent.history_fallback",
                session_id=session_id,
                history_len=len(history),
            )

    # ----- Build multimodal content if images are attached -----
    image_parts = file_parts or []
    image_content_blocks = []
    for fp in image_parts:
        mime = fp.get("mime", "")
        uuid = fp.get("uploadcare_uuid")
        if mime and mime.startswith("image/") and uuid:
            image_content_blocks.append({
                "type": "image",
                "source": {
                    "type": "url",
                    "url": f"https://ucarecdn.com/{uuid}/",
                },
            })

    if image_content_blocks:
        # Send multimodal message via AsyncIterable path
        content_blocks = image_content_blocks + [{"type": "text", "text": query_to_send}]

        async def _multimodal_prompt():
            yield {
                "type": "user",
                "message": {"role": "user", "content": content_blocks},
                "parent_tool_use_id": None,
                "session_id": "default",
            }

        await session.client.query(_multimodal_prompt())
    else:
        await session.client.query(query_to_send)

    # ----- Process responses -----
    async for event in _iter_response(
        session,
        subagent_map,
        flags,
        tracker,
        hook_event_queue,
        snapshot_svc=snapshot_svc,
        model_pricing=config.model_pricing,
    ):
        yield event

    # ----- Auto-reviewer: check implementation against plan -----
    if (
        flags.plan_text
        and not flags.plan_mode
        and session.worktree_path
    ):
        plan_path = os.path.join(
            session.worktree_path, ".claude", "plans", "plan.md"
        )
        if os.path.isfile(plan_path):
            try:
                log.info("run_agent.plan_review_start", session_id=session_id)
                review_prompt = get_plan_review_prompt()
                await session.client.query(review_prompt)
                async for event in _iter_response(
                    session,
                    subagent_map,
                    flags,
                    tracker,
                    hook_event_queue,
                    snapshot_svc=snapshot_svc,
                    model_pricing=config.model_pricing,
                ):
                    yield event
            except Exception:
                log.warning(
                    "run_agent.plan_review_failed",
                    session_id=session_id,
                    exc_info=True,
                )

    # ----- Persist session -----
    if session_store and session.sdk_session_id and conversation_id:
        try:
            await session_store.upsert(
                conversation_id=conversation_id,
                sdk_session_id=session.sdk_session_id,
                thread_ts=session_id if not is_web else None,
                worktree_path=session.worktree_path,
                model=session.model_override,
                plan_mode=session.plan_mode,
                can_code=session.can_code,
            )
        except Exception:
            log.warning(
                "run_agent.session_persist_failed",
                session_id=session_id,
                exc_info=True,
            )


async def _iter_response(
    session: SDKSession,
    subagent_map: dict[str, str],
    flags: MessageFlags,
    tracker: CostTracker,
    hook_event_queue: asyncio.Queue[RunnerEvent],
    *,
    snapshot_svc: SnapshotService | None = None,
    model_pricing: dict[str, dict[str, float]] | None = None,
) -> AsyncGenerator[RunnerEvent, None]:
    """Iterate SDK receive_response() and yield RunnerEvents.

    This is the core translation layer between the Claude Agent SDK
    message protocol and our typed event system.

    Emits 10 event types:
      - TextDelta, ToolStart, ToolEnd, SubagentSpawn (original 4 from SDK messages)
      - AgentStatus (subagent lifecycle — from state tracking + SubagentStop hook)
      - FileDiff (file modifications — derived from ToolEnd for Write/Edit tools)
      - StepStart, StepFinish (per-API-turn boundaries with snapshots)
      - Result, Error (terminal events)
    """
    from open_agent_tag.common.context import current_subagent, current_subagent_call_id

    last_model = "unknown"
    step_number = 0
    step_start_snapshot: str | None = None
    step_usage_before: dict[str, int] | None = None
    agent_last_status: dict[str, str] = {}  # agent_id -> last emitted status

    # File-modifying tools that produce FileDiff events
    _FILE_TOOLS = {"Write", "Edit", "MultiEdit"}

    async def _drain_hook_queue():
        """Yield all events that hooks enqueued."""
        while not hook_event_queue.empty():
            try:
                yield hook_event_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def _emit_step_finish() -> StepFinish | None:
        """Build a StepFinish event for the current step, if one is active."""
        nonlocal step_start_snapshot
        if step_number == 0:
            return None

        # Snapshot after the step
        after_snapshot: str | None = None
        files_changed: list[str] = []
        if snapshot_svc:
            after_snapshot = await snapshot_svc.track()
            if step_start_snapshot and after_snapshot:
                patch = await snapshot_svc.patch(step_start_snapshot)
                files_changed = patch.files

        # Per-step usage: compute from session delta
        usage = session.client.last_assistant_usage or {}
        tokens_in = usage.get("input_tokens", 0)
        tokens_out = usage.get("output_tokens", 0)
        tokens_cache_read = usage.get("cache_read_input_tokens", 0)
        tokens_cache_write = usage.get("cache_creation_input_tokens", 0)

        # Per-step cost (cache-aware)
        cost = 0.0
        pricing = (model_pricing or {}).get(last_model)
        if pricing:
            cost = (
                tokens_in * pricing.get("input", 0) / 1_000_000
                + tokens_cache_read * pricing.get("cache_read", pricing.get("input", 0) * 0.1) / 1_000_000
                + tokens_cache_write * pricing.get("cache_write", pricing.get("input", 0) * 1.25) / 1_000_000
                + tokens_out * pricing.get("output", 0) / 1_000_000
            )

        stop_reason = getattr(session, "_last_stop_reason", "") or ""

        step_start_snapshot = None
        return StepFinish(
            step_number=step_number,
            reason=stop_reason,
            snapshot=after_snapshot,
            model=last_model,
            cost_usd=cost,
            tokens_input=tokens_in,
            tokens_output=tokens_out,
            tokens_cache_read=tokens_cache_read,
            tokens_cache_write=tokens_cache_write,
            files_changed=files_changed,
        )

    def _maybe_agent_status(
        agent_id: str, agent_name: str, status: str, **kwargs
    ) -> AgentStatus | None:
        """Emit AgentStatus only on actual state change."""
        prev = agent_last_status.get(agent_id)
        if prev == status:
            return None
        agent_last_status[agent_id] = status
        return AgentStatus(agent_id=agent_id, agent_name=agent_name, status=status, **kwargs)

    async for msg in session.client.receive_response():
        # Drain any events that hooks enqueued during tool execution
        async for hook_event in _drain_hook_queue():
            yield hook_event

        if isinstance(msg, AssistantMessage):
            last_model = getattr(msg, "model", "unknown")
            stop_reason = getattr(msg, "stop_reason", "")
            # Stash stop_reason on session for StepFinish
            session._last_stop_reason = stop_reason  # type: ignore[attr-defined]

            # ----- StepFinish for previous step (delayed emission) -----
            if step_number > 0:
                sf = await _emit_step_finish()
                if sf:
                    yield sf

            # ----- StepStart for this step -----
            step_number += 1
            step_start_snapshot = await snapshot_svc.track() if snapshot_svc else None
            yield StepStart(step_number=step_number, snapshot=step_start_snapshot)

            parent_id = getattr(msg, "parent_tool_use_id", None)
            subagent_name = subagent_map.get(parent_id, "") if parent_id else ""

            # Set current_subagent so hooks (PreToolUse/PostToolUse) can read it
            subagent_token = current_subagent.set(subagent_name or None)
            subagent_cid_token = current_subagent_call_id.set(parent_id if subagent_name else None)

            # ----- AgentStatus for subagents -----
            has_text = False
            has_tools = False
            first_tool_name: str | None = None

            text_parts: list[str] = []
            tool_blocks: list[ToolUseBlock] = []
            for block in msg.content:
                if isinstance(block, ThinkingBlock) and flags.thinking:
                    yield TextDelta(
                        text=f"_{block.thinking}_",
                        subagent_name=subagent_name,
                    )
                elif isinstance(block, TextBlock):
                    has_text = True
                    text_parts.append(block.text)
                elif isinstance(block, ToolUseBlock):
                    has_tools = True
                    if first_tool_name is None:
                        first_tool_name = block.name
                    log.info("run_agent.tool_call", tool_name=block.name, tool_input=block.input)
                    tool_blocks.append(block)

            # Yield text BEFORE tools so the SSE text block is properly
            # closed by the first tool-input-start event.  This matches
            # the protocol expectation: text-start → text-delta → text-end
            # → tool-input-start → … → tool-output-available.
            if text_parts:
                yield TextDelta(
                    text="\n".join(text_parts),
                    subagent_name=subagent_name,
                )

            # Emit all ToolStarts at once so the UI shows every tool
            # card immediately, before sequential execution begins.
            for block in tool_blocks:
                if block.name == "Task":
                    agent_type = block.input.get("subagent_type", "subagent")
                    subagent_map[block.id] = agent_type
                    yield SubagentSpawn(
                        call_id=block.id,
                        agent_type=agent_type,
                        task_description=block.input.get("description", ""),
                    )

            # Emit AgentStatus for subagents based on content type
            if subagent_name and parent_id:
                if has_tools:
                    status_evt = _maybe_agent_status(
                        parent_id,
                        subagent_name,
                        "tool_calling",
                        current_tool=first_tool_name,
                    )
                    if status_evt:
                        yield status_evt
                elif has_text:
                    status_evt = _maybe_agent_status(
                        parent_id,
                        subagent_name,
                        "thinking",
                    )
                    if status_evt:
                        yield status_evt

            current_subagent.reset(subagent_token)
            current_subagent_call_id.reset(subagent_cid_token)

        elif isinstance(msg, ResultMessage):
            # Drain hook events first (includes final ToolEnd events)
            async for hook_event in _drain_hook_queue():
                yield hook_event

            # Emit StepFinish for the last step
            if step_number > 0:
                sf = await _emit_step_finish()
                if sf:
                    yield sf

            sdk_sid = getattr(msg, "session_id", None)
            if sdk_sid:
                session.sdk_session_id = sdk_sid

            usage = session.client.last_assistant_usage or getattr(msg, "usage", None)
            session_cost = msg.total_cost_usd or 0.0
            if usage:
                session.record_usage(
                    usage=usage,
                    model=last_model,
                    session_cost_usd=session_cost,
                )
                # Per-model breakdown from cost tracker
                model_breakdown = {}
                if session.cost_tracker:
                    model_breakdown = session.cost_tracker.summary_by_model()
                    session.cost_tracker.log_summary()

                log.info(
                    "run_agent.result_message",
                    context_tokens=session.context_tokens,
                    total_cost_usd=session_cost,
                    total_input_tokens=session.cost_tracker.total_input_tokens() if session.cost_tracker else 0,
                    total_output_tokens=session.cost_tracker.total_output_tokens() if session.cost_tracker else 0,
                    models_used=list(model_breakdown.keys()),
                    model_breakdown=model_breakdown,
                )

            hud_text = format_context_hud(
                input_tokens=session.context_tokens,
                context_window_size=get_context_window_size(last_model),
                total_cost_usd=session.total_cost_usd,
                turn_count=session.round_count,
            )

            yield Result(
                sdk_session_id=sdk_sid,
                context_tokens=session.context_tokens,
                total_cost_usd=session.total_cost_usd,
                total_input_tokens=session.cost_tracker.total_input_tokens() if session.cost_tracker else 0,
                total_output_tokens=session.cost_tracker.total_output_tokens() if session.cost_tracker else 0,
                round_count=session.round_count,
                last_model=last_model,
                usage=usage,
                model_breakdown=model_breakdown,
                hud_text=hud_text,
            )

    # Final drain of hook_event_queue after response stream ends
    async for hook_event in _drain_hook_queue():
        yield hook_event


# ---------------------------------------------------------------------------
# FileDiff derivation from ToolEnd events
# ---------------------------------------------------------------------------

_FILE_MODIFYING_TOOLS = {"Write", "Edit", "MultiEdit"}


def derive_file_diff(tool_end: ToolEnd) -> FileDiff | None:
    """Derive a FileDiff event from a ToolEnd event for file-modifying tools.

    Returns None if the tool is not file-modifying.
    """
    if tool_end.tool_name not in _FILE_MODIFYING_TOOLS:
        return None

    tool_input = tool_end.tool_input
    file_path = tool_input.get("file_path", "") or tool_input.get("path", "")
    if not file_path:
        return None

    language = _infer_language_from_path(file_path)

    if tool_end.tool_name == "Edit":
        old_str = tool_input.get("old_string", "")
        new_str = tool_input.get("new_string", "")
        additions = new_str.count("\n") + (1 if new_str else 0)
        deletions = old_str.count("\n") + (1 if old_str else 0)
        hunks = [{"old": old_str, "new": new_str}] if old_str or new_str else None
        return FileDiff(
            path=file_path,
            status="modified",
            language=language,
            hunks=hunks,
            additions=additions,
            deletions=deletions,
        )
    elif tool_end.tool_name == "MultiEdit":
        edits = tool_input.get("edits", [])
        hunks = []
        total_adds = 0
        total_dels = 0
        for edit in edits:
            old_s = edit.get("old_string", "")
            new_s = edit.get("new_string", "")
            total_adds += new_s.count("\n") + (1 if new_s else 0)
            total_dels += old_s.count("\n") + (1 if old_s else 0)
            hunks.append({"old": old_s, "new": new_s})
        return FileDiff(
            path=file_path,
            status="modified",
            language=language,
            hunks=hunks if hunks else None,
            additions=total_adds,
            deletions=total_dels,
        )
    elif tool_end.tool_name == "Write":
        content = tool_input.get("content", "")
        additions = content.count("\n") + (1 if content else 0)
        # Determine created vs modified from output
        is_new = not tool_end.is_error and (
            tool_end.output is not None and "created" in tool_end.output.lower()
        )
        return FileDiff(
            path=file_path,
            status="created" if is_new else "modified",
            language=language,
            additions=additions,
        )

    return None


_LANG_EXT_MAP = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".cpp": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".swift": "swift",
    ".kt": "kotlin",
    ".sh": "bash",
    ".sql": "sql",
    ".html": "html",
    ".css": "css",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
}


def _infer_language_from_path(filepath: str) -> str | None:
    """Infer language from file extension."""
    _, ext = os.path.splitext(filepath.lower())
    return _LANG_EXT_MAP.get(ext)
