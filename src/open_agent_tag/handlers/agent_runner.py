"""Slack-specific agent session runner — thin consumer of the transport-agnostic runner.

Delegates all SDK logic (session lifecycle, retries, event parsing) to
`open_agent_tag.agents.runner.run_agent()`. This module handles only Slack-specific
concerns: StreamSession, deliver_response, _set_status, plan buttons,
and message persistence to PostgreSQL.

The original `build_options`, `resolve_model`, and `_process_responses` have
been extracted to `open-agent-tag/agents/runner.py`.
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import async_sessionmaker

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
from open_agent_tag.agents.runner import derive_file_diff, run_agent
from open_agent_tag.agents.sdk_hooks import format_tool_status
from open_agent_tag.agents.sdk_session import SDKSessionManager
from open_agent_tag.api.streaming import MessagePersister
from open_agent_tag.common.config import Settings
from open_agent_tag.common.context import (
    SlackContext,
    current_conversation_id,
    current_slack_context,
    current_thread_ts,
    current_user_id,
)
from open_agent_tag.common.flags import MessageFlags
from open_agent_tag.db.engine import AsyncSessionFactory
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore
from open_agent_tag.db.repositories.user_repo import UserRepository
from open_agent_tag.handlers.delivery import deliver_response
from open_agent_tag.handlers.plan_buttons import build_plan_buttons
from open_agent_tag.handlers.stream_manager import (
    StreamSession,
    current_stream,
    register_stream,
    unregister_stream,
)
from open_agent_tag.services.title_generator import TitleGenerator
from open_agent_tag.services.worktree import WorktreeManager

log = structlog.get_logger("open_agent_tag.agent_runner")


async def _resolve_slack_user(
    client,
    slack_user_id: str,
    session_factory: async_sessionmaker | None = None,
) -> int | None:
    """Resolve a Slack user to a DB user ID, auto-creating if needed.

    Calls Slack API ``users.info`` to get the email, then
    ``create_or_get_by_email`` to get or create the DB user.
    Returns the DB user ID, or None on failure.

    Uses ``session_factory`` if provided, otherwise falls back to the
    global ``AsyncSessionFactory`` from ``open_agent_tag.db.engine``.
    """
    try:
        info = await client.users_info(user=slack_user_id)
        profile = info.get("user", {}).get("profile", {})
        email = profile.get("email")
        if not email:
            log.warning("slack_user.no_email", slack_user_id=slack_user_id)
            return None

        factory = session_factory or AsyncSessionFactory
        async with factory() as session:
            repo = UserRepository(session)
            user, created = await repo.create_or_get_by_email(
                email=email.strip().lower(),
                slack_user_id=slack_user_id,
            )
            await session.commit()
            if created:
                log.info(
                    "slack_user.auto_created",
                    user_id=user.id,
                    email=email,
                    slack_user_id=slack_user_id,
                )
            return user.id
    except Exception:
        log.exception("slack_user.resolution_failed", slack_user_id=slack_user_id)
        return None


async def _set_status(client, channel: str, thread_ts: str, status: str) -> None:
    """Set the assistant typing status in a thread."""
    try:
        await client.assistant_threads_setStatus(
            channel_id=channel,
            thread_ts=thread_ts,
            status=status,
        )
    except Exception:
        log.debug("slack.set_status_unsupported", channel=channel, thread_ts=thread_ts)


async def _generate_slack_title(
    title_generator: TitleGenerator,
    user_message: str,
    assistant_response: str,
    conversation_id: int,
    session_factory: async_sessionmaker,
) -> None:
    """Background task: generate title for a Slack conversation if it has none."""
    try:
        async with session_factory() as session:
            repo = ConversationRepository(session)
            conv = await repo.get_by_id(conversation_id)
            if conv is None or conv.title is not None:
                return
            title = await title_generator.generate(user_message, assistant_response)
            conv.title = title
            await session.commit()
        log.info("slack_title.generated", conversation_id=conversation_id, title=title)
    except Exception:
        log.exception("slack_title.failed", conversation_id=conversation_id)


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
    conversation_id: int | None = None,
    db_user_id: int | None = None,
    session_store: PostgresSessionStore | None = None,
    session_factory: async_sessionmaker | None = None,
    recipient_team_id: str | None = None,
    recipient_user_id: str | None = None,
    title_generator: TitleGenerator | None = None,
) -> None:
    """Run a query through the Claude Agent SDK session (Slack consumer).

    Delegates to `run_agent()` and consumes events with Slack-specific
    transport: StreamSession for real-time plan blocks, deliver_response
    for final text, _set_status for typing indicators.

    Also persists messages + parts to PostgreSQL via MessagePersister
    when conversation_id and session_factory are available.
    """
    # Set Slack context vars for hooks that need them
    current_thread_ts.set(thread_ts)
    current_slack_context.set(
        SlackContext(
            client=client,
            channel=channel,
            recipient_team_id=recipient_team_id,
            recipient_user_id=recipient_user_id,
        )
    )

    # Set user context — prefer pre-resolved db_user_id from _handle_query,
    # fall back to resolving here for backward compatibility
    if db_user_id is not None:
        current_user_id.set(db_user_id)
    elif recipient_user_id:
        resolved_id = await _resolve_slack_user(
            client, recipient_user_id, session_factory=session_factory
        )
        if resolved_id is not None:
            db_user_id = resolved_id
            current_user_id.set(db_user_id)

    # Set conversation ID so MCP tools (e.g. register_pr_review) can access it
    if conversation_id is not None:
        current_conversation_id.set(conversation_id)

    log.info(
        "slack_runner.start",
        thread_ts=thread_ts,
        channel=channel,
        plan_mode=flags.plan_mode,
        interim=flags.interim,
        is_proceed=is_proceed,
    )

    # Build a Slack-specific set_status callback for the runner's hooks
    async def slack_set_status(status: str) -> None:
        await _set_status(client, channel, thread_ts, status)

    # Show initial thinking status (unless streaming handles it)
    if not (flags.interim or flags.plan_mode):
        await _set_status(client, channel, thread_ts, "is thinking...")

    # Prepend Slack context to the user query
    slack_header = f"[Slack context — channel: {channel}, thread_ts: {thread_ts}]\n\n"
    full_query = slack_header + user_query

    # Determine if we should stream (plan mode or interim)
    deliver_interim = flags.plan_mode or flags.interim

    # Set up streaming plan block if needed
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

    last_text: str | None = None
    current_section: str | None = None
    first_section = True
    got_result = False

    # Set up message persister for DB dual-write (new persister per turn)
    persister: MessagePersister | None = None
    if session_factory and conversation_id and db_user_id:
        persister = MessagePersister(
            session_factory=session_factory,
            conversation_id=conversation_id,
            user_id=db_user_id,
        )

    # Launch Slack heartbeat — re-sends typing status every 30s to keep
    # Slack aware we're still working during long agent runs
    heartbeat_cancel = asyncio.Event()

    async def _slack_heartbeat():
        while not heartbeat_cancel.is_set():
            try:
                await asyncio.wait_for(heartbeat_cancel.wait(), timeout=30)
            except asyncio.TimeoutError:
                await _set_status(client, channel, thread_ts, "is working...")

    heartbeat_task = asyncio.create_task(_slack_heartbeat())

    try:
        # Persist user message before starting the agent
        if persister:
            try:
                await persister.create_user_message(user_query)
            except Exception:
                log.exception(
                    "slack_runner.persist_setup_failed",
                    conversation_id=conversation_id,
                )
                # Non-fatal — continue without persistence
                await persister.close()
                persister = None

        async for event in run_agent(
            user_query=full_query,
            flags=flags,
            config=config,
            sdk_manager=sdk_manager,
            mcp_server=mcp_server,
            worktree_root=worktree_root,
            worktree_manager=worktree_manager,
            is_proceed=is_proceed,
            repo_manager=repo_manager,
            can_code=can_code,
            session_store=session_store,
            session_id=thread_ts,
            conversation_id=conversation_id,
            set_status=slack_set_status,
        ):
            # Slack UI handling (unchanged)
            last_text = await _handle_slack_event(
                event=event,
                stream=stream,
                client=client,
                channel=channel,
                thread_ts=thread_ts,
                config=config,
                deliver_interim=deliver_interim,
                last_text=last_text,
                current_section=current_section,
                first_section=first_section,
            )

            # DB persistence (new — alongside Slack delivery)
            if persister:
                try:
                    if isinstance(event, Result):
                        await persister.finalize(event)
                    elif isinstance(event, Error):
                        await persister.handle_error(event)
                    else:
                        await persister.handle_event(event)

                    # Derive FileDiff from file-modifying ToolEnd events
                    if isinstance(event, ToolEnd):
                        file_diff = derive_file_diff(event)
                        if file_diff:
                            await persister.handle_event(file_diff)
                except Exception:
                    log.exception(
                        "slack_runner.persist_event_failed",
                        event_type=type(event).__name__,
                        conversation_id=conversation_id,
                    )

            # Track if we completed successfully
            if isinstance(event, Result):
                got_result = True

            # Update section tracking from events
            if isinstance(event, (TextDelta, ToolStart, SubagentSpawn)):
                subagent_name = ""
                if isinstance(event, (TextDelta, ToolStart)):
                    subagent_name = event.subagent_name
                elif isinstance(event, SubagentSpawn):
                    subagent_name = event.agent_type

                if stream and subagent_name != current_section:
                    if first_section:
                        first_section = False
                    elif subagent_name:
                        await stream.start_section(subagent_name)
                    else:
                        await stream.start_section("Main Agent")
                    current_section = subagent_name

    finally:
        heartbeat_cancel.set()
        heartbeat_task.cancel()
        await asyncio.gather(heartbeat_task, return_exceptions=True)
        if persister:
            await persister.flush_uncommitted()
            await persister.close()
        unregister_stream(thread_ts)
        if stream and stream.is_active:
            try:
                await asyncio.shield(stream.stop())
            except (Exception, asyncio.CancelledError):
                log.debug("slack_runner.stream_cleanup_on_cancel", exc_info=True)
        current_stream.set(None)
        await session_manager.unregister_session(thread_ts)

    # Deliver final accumulated text (non-streaming mode)
    if last_text:
        await deliver_response(
            client,
            channel,
            thread_ts,
            last_text,
            config=config,
        )

    # Generate title for Slack conversations that don't have one yet
    if got_result and title_generator and conversation_id and session_factory:
        asyncio.create_task(
            _generate_slack_title(
                title_generator=title_generator,
                user_message=user_query,
                assistant_response=last_text or "",
                conversation_id=conversation_id,
                session_factory=session_factory,
            )
        )

    # Send plan-mode buttons if the session was in plan mode
    if got_result and flags.plan_mode:
        session = sdk_manager.get_session(thread_ts)
        if session and session.plan_mode:
            await client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text="Do you want to implement this plan?",
                blocks=build_plan_buttons(),
            )


async def _handle_slack_event(
    *,
    event: RunnerEvent,
    stream: StreamSession | None,
    client,
    channel: str,
    thread_ts: str,
    config: Settings,
    deliver_interim: bool,
    last_text: str | None,
    current_section: str | None,
    first_section: bool,
) -> str | None:
    """Handle a single RunnerEvent for Slack transport.

    Returns updated `last_text` for non-streaming delivery accumulation.
    """
    if isinstance(event, TextDelta):
        if stream:
            await stream.append_text(event.text)
        elif deliver_interim:
            await deliver_response(
                client,
                channel,
                thread_ts,
                event.text,
                config=config,
            )
        else:
            # Accumulate for final delivery
            if last_text:
                last_text = f"{last_text}\n{event.text}"
            else:
                last_text = event.text

    elif isinstance(event, ToolStart):
        if stream:
            title = format_tool_status(
                event.tool_name,
                event.tool_input,
                prefix=event.subagent_name,
            )
            await stream.append_task(
                task_id=event.call_id,
                title=title,
                status="in_progress",
            )
        else:
            title = format_tool_status(
                event.tool_name,
                event.tool_input,
                prefix=event.subagent_name,
            )
            try:
                await _set_status(client, channel, thread_ts, title)
            except Exception:
                pass

    elif isinstance(event, ToolEnd):
        # ToolEnd is handled via the PostToolUse hook (build_stream_task_complete_hook)
        # which updates the StreamSession directly. The runner yields ToolEnd for
        # non-Slack consumers. For Slack, we only need to handle the case where
        # stream is active but the hook didn't fire (edge case).
        pass

    elif isinstance(event, SubagentSpawn):
        if stream:
            await stream.append_subagent_spawn(
                task_id=event.call_id,
                agent_type=event.agent_type,
            )

    elif isinstance(event, AgentStatus):
        # Subagent lifecycle events — update stream section title if applicable
        if stream and event.status == "done":
            await stream.update_plan_title(f"{event.agent_name}: done")

    elif isinstance(event, FileDiff):
        # File modifications — not shown in Slack (too verbose)
        pass

    elif isinstance(event, StepStart):
        # Step boundaries — could update plan block with step count
        pass

    elif isinstance(event, StepFinish):
        # Step finished — could show per-step cost in Slack
        pass

    elif isinstance(event, Result):
        if stream:
            await stream.append_text(f"\n\n{event.hud_text}")
            await stream.update_plan_title("Complete")
            await stream.stop()
            current_stream.set(None)
        else:
            if last_text:
                last_text = f"{last_text}\n\n{event.hud_text}"
            else:
                last_text = event.hud_text

    elif isinstance(event, Error):
        await _set_status(client, channel, thread_ts, "")
        if stream and stream.is_active:
            await stream.update_plan_title("Error")
            await stream.stop()
            current_stream.set(None)
        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text=f":warning: {event.message}",
        )
        last_text = None

    elif isinstance(event, Waiting):
        if stream and stream.is_active:
            await stream.update_plan_title("Retrying...")
            await stream.stop()
            current_stream.set(None)
        await _set_status(
            client, channel, thread_ts,
            f"Retrying... (attempt {event.attempt}/{event.max_attempts})",
        )

    return last_text
