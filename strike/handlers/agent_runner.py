"""Agent session runner — builds SDK options and executes query loops."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions, CLIConnectionError, CLIJSONDecodeError
from claude_agent_sdk.types import (
    AssistantMessage,
    ResultMessage,
    SandboxSettings,
    TextBlock,
    ThinkingBlock,
    ToolUseBlock,
)

from strike.agents.definitions import ALL_SUB_AGENTS
from strike.agents.sdk_hooks import build_hooks, format_tool_status
from strike.agents.sdk_session import SDKSession, SDKSessionManager
from strike.common.config import Settings
from strike.common.context import current_thread_ts, current_slack_context, SlackContext
from strike.common.cost import CostTracker
from strike.common.flags import MessageFlags
from strike.common.formatting.hud import format_context_hud
from strike.common.llm_settings import MODEL_ALIASES, build_model_env, get_context_window_size
from strike.handlers.delivery import deliver_response
from strike.handlers.plan_buttons import build_plan_buttons
from strike.handlers.stream_manager import (
    StreamSession,
    current_stream,
    register_stream,
    unregister_stream,
)
from strike.prompts.builder import build_system_prompt, get_plan_mode_prefix
from strike.services.session_store import SessionStore
from strike.services.worktree import WorktreeManager

log = logging.getLogger("strike.agent_runner")

_MODEL_ALIASES = MODEL_ALIASES

_AGENT_MAX_RETRIES = 3
_AGENT_BACKOFF_BASE = 2.0


def resolve_model(flags: MessageFlags, config: Settings) -> str:
    """Resolve the model to use based on flags and config."""
    if flags.model:
        if flags.model in _MODEL_ALIASES:
            return _MODEL_ALIASES[flags.model]
        if "/" in flags.model:
            return flags.model
        return config.claude_model
    return config.claude_model


def build_options(
    flags: MessageFlags,
    config: Settings,
    channel: str,
    thread_ts: str,
    client,
    session_holder: list[SDKSession | None],
    mcp_server: Any,
    start_time: float,
    worktree_root: str | None = None,
    repo_manager: Any = None,
    can_code: bool = True,
) -> ClaudeAgentOptions:
    """Build ClaudeAgentOptions for a new SDK session."""
    model = resolve_model(flags, config)
    system_prompt = build_system_prompt(config)

    async def set_status(status: str) -> None:
        await _set_status(client, channel, thread_ts, status)

    hooks = build_hooks(
        set_status=set_status,
        session_holder=session_holder,
        start_time=start_time,
        lsp_enabled=config.lsp_enabled and bool(config.lsp_plugin_dirs),
        repo_manager=repo_manager,
        can_code=can_code,
    )

    cwd: str | None = None
    add_dirs: list[str] = []
    if worktree_root and not flags.plan_mode:
        if can_code:
            # Normal mode: create worktree for authorized users
            task_dir = os.path.join(worktree_root, thread_ts)
            os.makedirs(task_dir, exist_ok=True)
            cwd = task_dir
            add_dirs.append(os.path.join(worktree_root, os.pardir, "repos"))
        else:
            # Non-engineer: use repos dir (read-only)
            repos_dir = os.path.join(worktree_root, os.pardir, "repos")
            cwd = repos_dir
    elif worktree_root and flags.plan_mode:
        # Plan mode: no worktree, CWD = repos/ for read-only exploration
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

    # Build allowed tools list — filter based on coding permission
    allowed = [
        "mcp__strike__*",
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

    # Filter out coding tools for non-engineers
    # Note: create_worktree/commit_and_pr are blocked via call_tool unwrap in sdk_hooks
    if not can_code:
        coding_tools = {
            "Write",
            "Edit",
            "Bash",
        }
        allowed = [t for t in allowed if t not in coding_tools]

    # LSP plugins and env
    plugins = []
    env: dict[str, str] = {}
    if config.lsp_enabled and config.lsp_plugin_dirs:
        allowed.append("LSP")
        plugins = [{"type": "local", "path": p} for p in config.lsp_plugin_dirs]
        env["ENABLE_LSP_TOOL"] = "1"

    # Allow binary to truncate oversized MCP results in-memory
    env["ENABLE_MCP_LARGE_OUTPUT_FILES"] = "1"

    # Model routing env vars
    model = resolve_model(flags, config)
    model_env = build_model_env(model, config.proxy_port)
    env.update(model_env)

    return ClaudeAgentOptions(
        mcp_servers={"strike": mcp_server},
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


async def _set_status(client, channel: str, thread_ts: str, status: str) -> None:
    """Set the assistant typing status in a thread."""
    try:
        await client.assistant_threads_setStatus(
            channel_id=channel,
            thread_ts=thread_ts,
            status=status,
        )
    except Exception:
        log.debug("assistant.threads.setStatus not supported in this context")


async def _process_responses(
    session: SDKSession,
    stream: StreamSession | None,
    subagent_map: dict[str, str],
    flags: MessageFlags,
    config: Settings,
    client,
    channel: str,
    thread_ts: str,
    tracker: CostTracker,
    deliver_interim: bool,
) -> str | None:
    """Process receive_response() messages. Returns last assistant text or None."""
    from strike.handlers.stream_manager import current_subagent

    last_model = "unknown"
    last_text: str | None = None
    current_section: str | None = None  # Track which subagent section we're in
    first_section = True  # Skip header for very first section (main agent start)

    async for msg in session.client.receive_response():
        if isinstance(msg, AssistantMessage):
            last_model = getattr(msg, "model", "unknown")

            parent_id = getattr(msg, "parent_tool_use_id", None)
            subagent_name = subagent_map.get(parent_id, "") if parent_id else ""
            subagent_token = current_subagent.set(subagent_name or None)

            # Switch agent section for grouped plan blocks
            if stream and subagent_name != current_section:
                if first_section:
                    first_section = False
                elif subagent_name:
                    await stream.start_section(subagent_name)
                else:
                    await stream.start_section("Main Agent")
                current_section = subagent_name

            message_parts: list[str] = []
            for block in msg.content:
                if isinstance(block, ThinkingBlock) and flags.thinking:
                    if stream:
                        await stream.append_text(f"_{block.thinking}_")
                    else:
                        message_parts.append(f"**💭 Thinking:** _{block.thinking}_")
                elif isinstance(block, TextBlock):
                    message_parts.append(block.text)
                elif isinstance(block, ToolUseBlock):
                    log.info("Tool call: %s(%s)", block.name, block.input)

                    if block.name == "Task":
                        agent_type = block.input.get("subagent_type", "subagent")
                        subagent_map[block.id] = agent_type
                        if stream:
                            await stream.append_subagent_spawn(
                                task_id=block.id,
                                agent_type=agent_type,
                            )
                    elif stream:
                        title = format_tool_status(
                            block.name,
                            block.input,
                            prefix=subagent_name,
                        )
                        await stream.append_task(
                            task_id=block.id,
                            title=title,
                            status="in_progress",
                        )
                    else:
                        title = format_tool_status(
                            block.name,
                            block.input,
                            prefix=subagent_name,
                        )
                        try:
                            await _set_status(client, channel, thread_ts, title)
                        except Exception:
                            pass

            current_subagent.reset(subagent_token)

            if message_parts:
                if stream:
                    await stream.append_text("\n".join(message_parts))
                elif deliver_interim:
                    text = "\n".join(message_parts)
                    await deliver_response(
                        client,
                        channel,
                        thread_ts,
                        text,
                        config=config,
                        cost_tracker=tracker,
                    )
                else:
                    last_text = "\n".join(message_parts)

        elif isinstance(msg, ResultMessage):
            sdk_sid = getattr(msg, "session_id", None)
            if sdk_sid:
                session.sdk_session_id = sdk_sid

            # Use per-message usage from last assistant message (accurate context snapshot)
            # rather than ResultMessage.usage which is cumulative across all API calls.
            usage = session.client.last_assistant_usage or getattr(msg, "usage", None)
            session_cost = msg.total_cost_usd or 0.0
            if usage:
                session.record_usage(
                    usage=usage,
                    model=last_model,
                    session_cost_usd=session_cost,
                )
                log.info(
                    "ResultMessage: context=%d tokens (in=%d, cache_create=%d, cache_read=%d, out=%d), cost=$%.4f",
                    session.context_tokens,
                    usage.get("input_tokens", 0),
                    usage.get("cache_creation_input_tokens", 0),
                    usage.get("cache_read_input_tokens", 0),
                    usage.get("output_tokens", 0),
                    session_cost,
                )

            # Build context HUD line to append as footer
            hud_text = format_context_hud(
                input_tokens=session.context_tokens,
                context_window_size=get_context_window_size(last_model),
                total_cost_usd=session.total_cost_usd,
                turn_count=session.round_count,
            )

            if stream:
                await stream.append_text(f"\n\n{hud_text}")
                await stream.update_plan_title("Complete")
                await stream.stop()
                current_stream.set(None)
            else:
                # Append to last_text so it's delivered as part of the response
                if last_text:
                    last_text = f"{last_text}\n\n{hud_text}"
                else:
                    last_text = hud_text

            if session.plan_mode:
                await client.chat_postMessage(
                    channel=channel,
                    thread_ts=thread_ts,
                    text="Do you want to implement this plan?",
                    blocks=build_plan_buttons(),
                )

    return last_text


async def run_agent_session(
    *,
    user_query: str,
    flags: MessageFlags,
    channel: str,
    thread_ts: str,
    bot_user_id: str | None,
    config: Settings,
    client,
    session_manager,
    sdk_manager: SDKSessionManager,
    mcp_server: Any,
    worktree_root: str | None = None,
    worktree_manager: WorktreeManager | None = None,
    is_proceed: bool = False,
    repo_manager: Any = None,
    can_code: bool = True,
    session_store: SessionStore | None = None,
    recipient_team_id: str | None = None,
    recipient_user_id: str | None = None,
) -> None:
    """Run a query through the Claude Agent SDK session."""
    current_thread_ts.set(thread_ts)
    current_slack_context.set(
        SlackContext(
            client=client,
            channel=channel,
            recipient_team_id=recipient_team_id,
            recipient_user_id=recipient_user_id,
        )
    )

    start_time = time.monotonic()
    tracker = CostTracker(f"sdk_session_{thread_ts}")
    tracker.set_phase("agent")

    session_holder: list[SDKSession | None] = [None]

    for attempt in range(_AGENT_MAX_RETRIES + 1):
        try:
            # Skip the status indicator when streaming is active — the plan block
            # already shows progress and the status creates a duplicate Strike message.
            if not (flags.interim or flags.plan_mode):
                await _set_status(client, channel, thread_ts, "is thinking...")

            if is_proceed and worktree_root and worktree_manager:
                # Proceed flow: create worktree BEFORE session so CWD is set
                # Only if user is authorized to code
                if can_code:
                    prev_worktree = sdk_manager.get_worktree_for_thread(thread_ts)
                    if prev_worktree:
                        wt_path = await worktree_manager.create_from_worktree(
                            task_id=thread_ts,
                            repo=os.path.basename(prev_worktree),
                            source_worktree=prev_worktree,
                        )
                    else:
                        # No previous worktree (plan started fresh) — branch from main
                        # Find the first repo in base repos dir
                        repos_dir = os.path.join(worktree_root, os.pardir, "repos")
                        repos = (
                            [
                                d
                                for d in os.listdir(repos_dir)
                                if os.path.isdir(os.path.join(repos_dir, d))
                                and not d.startswith(".")
                            ]
                            if os.path.isdir(repos_dir)
                            else []
                        )
                        repo_name = repos[0] if repos else "default"
                        wt_path = await worktree_manager.create_worktree(
                            task_id=thread_ts,
                            repo=repo_name,
                        )
                    # Build options with the new worktree as CWD
                    proceed_worktree_root = worktree_root
                else:
                    # Non-engineer: use repos dir (read-only)
                    proceed_worktree_root = None

                def options_factory():
                    return build_options(
                        flags,
                        config,
                        channel,
                        thread_ts,
                        client,
                        session_holder,
                        mcp_server,
                        start_time,
                        proceed_worktree_root,
                        repo_manager,
                        can_code,
                    )

                session = await sdk_manager.create_fresh_session(
                    thread_ts,
                    flags,
                    options_factory,
                    is_proceed=True,
                    cost_tracker=tracker,
                    model_pricing=config.model_pricing,
                    can_code=can_code,
                )
                if can_code:
                    session.worktree_path = wt_path
                    sdk_manager.record_worktree(thread_ts, wt_path)
            else:
                # Normal flow or plan mode
                def options_factory():
                    return build_options(
                        flags,
                        config,
                        channel,
                        thread_ts,
                        client,
                        session_holder,
                        mcp_server,
                        start_time,
                        worktree_root,
                        repo_manager,
                        can_code,
                    )

                session = await sdk_manager.get_or_create(
                    thread_ts,
                    flags,
                    options_factory,
                    cost_tracker=tracker,
                    model_pricing=config.model_pricing,
                    can_code=can_code,
                )

                # Track worktree for normal mode sessions (only for authorized users)
                if can_code and worktree_root and not flags.plan_mode:
                    task_dir = os.path.join(worktree_root, thread_ts)
                    session.worktree_path = task_dir
                    sdk_manager.record_worktree(thread_ts, task_dir)
            session_holder[0] = session

            slack_header = f"[Slack context — channel: {channel}, thread_ts: {thread_ts}]\n\n"
            query_to_send = user_query
            if flags.plan_mode and session.plan_mode:
                query_to_send = get_plan_mode_prefix() + "\n\n" + user_query
            query_to_send = slack_header + query_to_send

            await session.client.query(query_to_send)
            deliver_interim = session.plan_mode or flags.interim
            subagent_map: dict[str, str] = {}

            # Start streaming if interim mode is active
            stream: StreamSession | None = None
            if deliver_interim:
                stream = StreamSession(
                    client,
                    channel,
                    thread_ts,
                    recipient_team_id=recipient_team_id,
                    recipient_user_id=recipient_user_id,
                )
                started = await stream.start("plan")
                if not started:
                    stream = None
            if stream:
                current_stream.set(stream)
                register_stream(thread_ts, stream)
                await stream.update_plan_title("Analyzing request...")

            try:
                last_text = await _process_responses(
                    session,
                    stream,
                    subagent_map,
                    flags,
                    config,
                    client,
                    channel,
                    thread_ts,
                    tracker,
                    deliver_interim,
                )
            finally:
                unregister_stream(thread_ts)
                # Ensure stream is stopped on any exception, including CancelledError.
                # asyncio.shield prevents the stop() await from being aborted mid-call.
                if stream and stream.is_active:
                    try:
                        await asyncio.shield(stream.stop())
                    except (Exception, asyncio.CancelledError):
                        log.debug("stream cleanup on cancel", exc_info=True)
                current_stream.set(None)

            if last_text:
                await deliver_response(
                    client,
                    channel,
                    thread_ts,
                    last_text,
                    config=config,
                    cost_tracker=tracker,
                )

            # Persist session mapping for cross-restart resume
            if session_store and session.sdk_session_id:
                try:
                    await session_store.upsert(
                        thread_ts=thread_ts,
                        channel=channel,
                        sdk_session_id=session.sdk_session_id,
                        worktree_path=session.worktree_path,
                        model=session.model_override,
                        plan_mode=session.plan_mode,
                        can_code=session.can_code,
                    )
                except Exception:
                    log.warning(
                        "Failed to persist session for thread %s",
                        thread_ts,
                        exc_info=True,
                    )

            return

        except asyncio.CancelledError:
            log.info("Agent session cancelled for thread %s", thread_ts)
            raise  # Re-raise to properly stop the task
        except CLIJSONDecodeError as exc:
            log.warning(
                "Buffer size exceeded for thread %s (attempt %d): %s",
                thread_ts,
                attempt,
                exc,
            )
            # Tell the agent to retry with smaller output
            try:
                await session.client.query(
                    "Your previous response exceeded the maximum message buffer size. "
                    "Please retry with a shorter response. If a tool returned a large "
                    "result, summarize the key findings instead of including the full output."
                )
                last_text = await _process_responses(
                    session,
                    stream,
                    subagent_map,
                    flags,
                    config,
                    client,
                    channel,
                    thread_ts,
                    tracker,
                    deliver_interim,
                )
                if last_text:
                    await deliver_response(
                        client,
                        channel,
                        thread_ts,
                        last_text,
                        config=config,
                        cost_tracker=tracker,
                    )
                continue
            except CLIConnectionError:
                # Subprocess died during recovery — evict so retry loop
                # respawns from the on-disk session history via SQLite
                log.warning(
                    "Subprocess died during buffer-error recovery for thread %s, "
                    "evicting session for respawn",
                    thread_ts,
                )
                await sdk_manager.evict_dead(thread_ts)
                if attempt == _AGENT_MAX_RETRIES:
                    await _set_status(client, channel, thread_ts, "")
                    await client.chat_postMessage(
                        channel=channel,
                        thread_ts=thread_ts,
                        text=":warning: Sorry, I hit an error while processing your request. Please try again.",
                    )
                    return
                delay = _AGENT_BACKOFF_BASE**attempt
                await asyncio.sleep(delay)
            except Exception:
                log.exception("Recovery from buffer error also failed")
                if attempt == _AGENT_MAX_RETRIES:
                    await _set_status(client, channel, thread_ts, "")
                    await client.chat_postMessage(
                        channel=channel,
                        thread_ts=thread_ts,
                        text=":warning: Sorry, I hit an error while processing your request. Please try again.",
                    )
                    return
                delay = _AGENT_BACKOFF_BASE**attempt
                await asyncio.sleep(delay)
        except CLIConnectionError:
            log.warning(
                "Dead subprocess for thread %s (attempt %d), evicting session",
                thread_ts,
                attempt,
            )
            await sdk_manager.evict_dead(thread_ts)

            if attempt == _AGENT_MAX_RETRIES:
                await _set_status(client, channel, thread_ts, "")
                await client.chat_postMessage(
                    channel=channel,
                    thread_ts=thread_ts,
                    text=":warning: Sorry, I hit an error while processing your request. Please try again.",
                )
                return

            delay = _AGENT_BACKOFF_BASE**attempt
            await asyncio.sleep(delay)
        except Exception:
            log.exception("Agent failed for query: %s (attempt %d)", user_query, attempt)

            if attempt == _AGENT_MAX_RETRIES:
                await _set_status(client, channel, thread_ts, "")
                await client.chat_postMessage(
                    channel=channel,
                    thread_ts=thread_ts,
                    text=":warning: Sorry, I hit an error while processing your request. Please try again.",
                )
                return

            delay = _AGENT_BACKOFF_BASE**attempt
            await asyncio.sleep(delay)

        finally:
            await session_manager.unregister_session(thread_ts)
