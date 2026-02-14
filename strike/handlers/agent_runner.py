"""Agent session runner — builds SDK options and executes query loops."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions
from claude_agent_sdk.types import (
    AssistantMessage,
    ResultMessage,
    SandboxSettings,
    TextBlock,
    ThinkingBlock,
    ToolUseBlock,
)

from strike.agents.definitions import ALL_SUB_AGENTS
from strike.agents.sdk_hooks import build_hooks
from strike.agents.sdk_session import SDKSession, SDKSessionManager
from strike.common.config import Settings
from strike.common.context import current_thread_ts
from strike.common.cost import CostTracker
from strike.common.flags import MessageFlags
from strike.handlers.delivery import deliver_response
from strike.handlers.plan_buttons import build_plan_buttons
from strike.prompts.builder import build_system_prompt, get_plan_mode_prefix

log = logging.getLogger("strike.agent_runner")

# Model alias → full model ID mapping
_MODEL_ALIASES: dict[str, str] = {
    "opus": "claude-opus-4-6",
    "sonnet": "claude-sonnet-4-5-20250929",
    "haiku": "claude-haiku-4-5-20251001",
}

_AGENT_MAX_RETRIES = 3
_AGENT_BACKOFF_BASE = 2.0


def resolve_model(flags: MessageFlags, config: Settings) -> str:
    """Resolve the model to use based on flags and config."""
    if flags.model:
        return _MODEL_ALIASES.get(flags.model, config.claude_model)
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
    )

    cwd: str | None = None
    add_dirs: list[str] = []
    if worktree_root:
        task_dir = os.path.join(worktree_root, thread_ts)
        os.makedirs(task_dir, exist_ok=True)
        cwd = task_dir
        add_dirs.append(os.path.join(worktree_root, os.pardir, "repos"))

    sandbox: SandboxSettings | None = None
    if config.sandbox_enabled:
        sandbox = SandboxSettings(
            enabled=True,
            autoAllowBashIfSandboxed=True,
            excludedCommands=config.sandbox_excluded_commands,
            allowUnsandboxedCommands=False,
            enableWeakerNestedSandbox=True,
        )

    return ClaudeAgentOptions(
        mcp_servers={"strike": mcp_server},
        allowed_tools=[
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
        ],
        permission_mode="bypassPermissions",
        model=model,
        system_prompt=system_prompt,
        hooks=hooks,
        agents=ALL_SUB_AGENTS,
        cwd=cwd,
        sandbox=sandbox,
        add_dirs=add_dirs,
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
) -> None:
    """Run a query through the Claude Agent SDK session."""
    current_thread_ts.set(thread_ts)

    start_time = time.monotonic()
    tracker = CostTracker(f"sdk_session_{thread_ts}")
    tracker.set_phase("agent")

    session_holder: list[SDKSession | None] = [None]

    for attempt in range(_AGENT_MAX_RETRIES + 1):
        try:
            await _set_status(client, channel, thread_ts, "is thinking...")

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
                )

            session = await sdk_manager.get_or_create(
                thread_ts,
                flags,
                options_factory,
                cost_tracker=tracker,
                model_pricing=config.model_pricing,
            )
            session_holder[0] = session

            query_to_send = user_query
            if flags.plan_mode and session.plan_mode:
                query_to_send = get_plan_mode_prefix() + "\n\n" + user_query

            await session.client.query(query_to_send)
            async for msg in session.client.receive_response():
                if isinstance(msg, AssistantMessage):
                    model = getattr(msg, "model", "unknown")
                    usage = getattr(msg, "usage", None)
                    if usage:
                        session.record_usage(
                            input_tokens=usage.get("input_tokens", 0),
                            output_tokens=usage.get("output_tokens", 0),
                            model=model,
                        )

                    message_parts: list[str] = []
                    for block in msg.content:
                        if isinstance(block, TextBlock):
                            message_parts.append(block.text)
                        elif isinstance(block, ThinkingBlock) and flags.thinking:
                            message_parts.append(f"**💭 Thinking:** _{block.thinking}_")
                        elif isinstance(block, ToolUseBlock):
                            log.info("Tool call: %s(%s)", block.name, block.input)

                    if message_parts:
                        text = "\n".join(message_parts)
                        await deliver_response(client, channel, thread_ts, text)

                elif isinstance(msg, ResultMessage):
                    usage = getattr(msg, "usage", None)
                    if usage:
                        log.info(
                            "ResultMessage: %d in + %d out tokens, cost=$%.4f",
                            usage.get("input_tokens", 0),
                            usage.get("output_tokens", 0),
                            msg.total_cost_usd or 0.0,
                        )

                    if session.plan_mode:
                        await client.chat_postMessage(
                            channel=channel,
                            thread_ts=thread_ts,
                            text="Do you want to implement this plan?",
                            blocks=build_plan_buttons(),
                        )

            return

        except Exception:
            log.exception(
                "Agent failed for query: %s (attempt %d)", user_query, attempt
            )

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
