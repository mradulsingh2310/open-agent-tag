"""Slack event handlers — message handling, session loops, edits, cancels.

All functions accept a SlackAppContext instead of reading module-level globals.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from claude_agent_sdk.types import AssistantMessage, ResultMessage, TextBlock

from open_agent_tag.common.flags import MessageFlags, parse_message_flags
from open_agent_tag.common.formatting.hud import _format_tokens, format_context_hud
from open_agent_tag.common.llm_settings import get_context_window_size
from open_agent_tag.common.models import QueuedMessage
from open_agent_tag.common.session import get_session_manager
from open_agent_tag.db.models.enums import ConversationSource
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.user_repo import UserRepository
from open_agent_tag.handlers.agent_runner import _resolve_slack_user, run_agent_session
from open_agent_tag.handlers.question_registry import QuestionRegistry
from open_agent_tag.handlers.slack_context import SlackAppContext
from open_agent_tag.handlers.slack_helpers import (
    _HOURGLASS_REACTION,
    _IMAGE_MIME_TYPES,
    _JAM_LINK_RE,
    _MENTION_RE,
    _build_jam_bug_query,
    _extract_file_metadata,
    _fetch_plan_by_walking_back,
    _fetch_thread_context_for_reply,
    _format_file_annotations,
)

log = logging.getLogger("open_agent_tag.slack")


# ── User + Conversation resolution for Slack ────────────────────────


async def _resolve_slack_conversation(
    *,
    client,
    slack_user_id: str,
    channel: str,
    thread_ts: str,
    session_factory,
) -> tuple[int | None, int | None]:
    """Resolve the DB user and get-or-create a Conversation for a Slack thread.

    Returns (db_user_id, conversation_id). Either may be None on failure.
    """
    db_user_id = await _resolve_slack_user(client, slack_user_id, session_factory=session_factory)
    if db_user_id is None:
        return None, None

    try:
        async with session_factory() as session:
            conv_repo = ConversationRepository(session)
            conv = await conv_repo.get_by_slack_thread(channel, thread_ts)
            if conv is None:
                conv = await conv_repo.create(
                    owner_id=db_user_id,
                    source=ConversationSource.SLACK,
                    slack_channel_id=channel,
                    slack_thread_ts=thread_ts,
                )
            await session.commit()
            return db_user_id, conv.id
    except Exception:
        log.exception(
            "slack_conversation.resolution_failed",
            extra={"channel": channel, "thread_ts": thread_ts},
        )
        return db_user_id, None


# ── Session loop + edit helpers ──────────────────────────────────────


async def _run_session_loop(
    *,
    initial_query: str,
    session_manager,
    **session_kwargs,
) -> None:
    """Run a query then drain the queue, reusing the same SDK session."""
    query = initial_query
    while True:
        task = asyncio.create_task(
            run_agent_session(
                user_query=query,
                session_manager=session_manager,
                **session_kwargs,
            )
        )
        session_manager.register_session(session_kwargs["thread_ts"], task)
        await task

        queued = await session_manager.dequeue_all(session_kwargs["thread_ts"])
        if not queued:
            break
        query = queued[0].text
        for msg in queued[1:]:
            await session_manager.enqueue(session_kwargs["thread_ts"], msg)

    await session_manager.clear_queue(session_kwargs["thread_ts"])


async def _respawn_after_cancel(
    thread_ts: str,
    session_manager,
    **session_kwargs,
) -> None:
    """Wait for the cancelled task to finish, then drain the queue."""
    existing_task = session_manager._active_tasks.get(thread_ts)
    if existing_task:
        try:
            await asyncio.wait_for(asyncio.shield(existing_task), timeout=5.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    queued = await session_manager.dequeue_all(thread_ts)
    if not queued:
        return

    initial_query = queued[0].text
    for msg in queued[1:]:
        await session_manager.enqueue(thread_ts, msg)

    await _run_session_loop(
        initial_query=initial_query,
        session_manager=session_manager,
        **session_kwargs,
    )


async def _handle_edit(
    event: dict[str, Any],
    client,
    ctx: SlackAppContext,
    repo_manager: Any = None,
) -> None:
    """Handle message_changed events where @Open Agent Tag is mentioned."""
    message = event.get("message", {})
    prev = event.get("previous_message", {})

    new_text = message.get("text", "")
    old_text = prev.get("text", "")
    original_ts = message.get("ts", "")
    thread_ts = message.get("thread_ts") or original_ts
    channel = event.get("channel", "")
    user_id = message.get("user", "")

    try:
        edit_ts = float(event.get("event_ts", time.time()))
        orig_ts_float = float(original_ts) if original_ts else edit_ts
    except (ValueError, TypeError):
        return

    if not ctx.bot_user_id or f"<@{ctx.bot_user_id}>" not in new_text:
        return

    if (edit_ts - orig_ts_float) > 600:
        return

    clean_new = _MENTION_RE.sub("", new_text).strip()
    clean_old = _MENTION_RE.sub("", old_text).strip()
    edit_msg = f"[EDIT] Original: '{clean_old}' → Updated: '{clean_new}'"

    files = _extract_file_metadata(message)
    if files:
        annotation = _format_file_annotations(files)
        if annotation:
            edit_msg = f"{annotation}\n\n---\n\n{edit_msg}"

    if original_ts != thread_ts:
        thread_context = await _fetch_thread_context_for_reply(
            client, channel, thread_ts, original_ts, limit=10
        )
        if thread_context:
            edit_msg = f"**Thread Context:**\n\n{thread_context}\n\n---\n\n**{edit_msg}**"

    session_manager = get_session_manager()

    can_code = True
    if ctx.team_auth and user_id:
        can_code = ctx.team_auth.is_member(user_id)

    # Resolve DB user + conversation for persistence
    db_user_id: int | None = None
    conversation_id: int | None = None
    if ctx.session_factory and user_id:
        db_user_id, conversation_id = await _resolve_slack_conversation(
            client=client,
            slack_user_id=user_id,
            channel=channel,
            thread_ts=thread_ts,
            session_factory=ctx.session_factory,
        )

    session_kwargs: dict[str, Any] = dict(
        flags=MessageFlags(),
        channel=channel,
        thread_ts=thread_ts,
        bot_user_id=ctx.bot_user_id,
        config=ctx.config,
        client=client,
        sdk_manager=ctx.sdk_manager,
        mcp_server=ctx.mcp_server,
        worktree_root=ctx.worktree_manager.WORKTREE_ROOT if ctx.worktree_manager else None,
        worktree_manager=ctx.worktree_manager,
        is_proceed=False,
        repo_manager=repo_manager or ctx.repo_manager,
        can_code=can_code,
        conversation_id=conversation_id,
        db_user_id=db_user_id,
        session_store=ctx.session_store,
        session_factory=ctx.session_factory,
        title_generator=ctx.title_generator,
    )

    # State 1: Message still queued
    if await session_manager.update_queued(thread_ts, original_ts, clean_new):
        return

    # State 2: Agent actively running
    if await session_manager.is_active(thread_ts):
        task = session_manager._active_tasks.get(thread_ts)
        if task and not task.done():
            task.cancel()
        await session_manager.enqueue_priority(
            thread_ts,
            QueuedMessage(text=edit_msg, user_id=user_id, ts=original_ts, channel=channel),
        )
        asyncio.create_task(_respawn_after_cancel(thread_ts, session_manager, **session_kwargs))
        return

    # State 3: Already replied, SDK session still alive
    if ctx.sdk_manager and ctx.mcp_server and ctx.sdk_manager.get_session(thread_ts):
        task = asyncio.create_task(
            run_agent_session(
                user_query=edit_msg, session_manager=session_manager, **session_kwargs
            )
        )
        session_manager.register_session(thread_ts, task)
        return


# ── /compact handler ─────────────────────────────────────────────────


async def _handle_compact(
    *,
    channel: str,
    thread_ts: str,
    client,
    ctx: SlackAppContext,
    user_id: str | None = None,
    team_id: str | None = None,
) -> None:
    """Send /compact to the SDK session and report token savings."""
    from open_agent_tag.handlers.stream_manager import StreamSession

    session = ctx.sdk_manager.get_session(thread_ts)
    if session is None:
        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text="No active conversation to compact. Start a conversation first.",
        )
        return

    pre_tokens = session.context_tokens

    # Use streaming message for real-time progress
    stream = StreamSession(
        client,
        channel,
        thread_ts,
        recipient_team_id=team_id,
        recipient_user_id=user_id,
    )
    started = await stream.start("compact")
    if started:
        await stream.update_plan_title("Compacting conversation...")
    else:
        # Fallback to regular message if streaming unavailable
        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text="Compacting conversation...",
        )

    try:
        await session.client.query("/compact")

        last_model = session.model_override or "unknown"
        async for msg in session.client.receive_response():
            if isinstance(msg, ResultMessage):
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

        post_tokens = session.context_tokens
        ctx_window = get_context_window_size(last_model)
        hud_text = format_context_hud(
            input_tokens=post_tokens,
            context_window_size=ctx_window,
            total_cost_usd=session.total_cost_usd,
            turn_count=session.round_count,
        )

        if pre_tokens > 0 and post_tokens < pre_tokens:
            pct_saved = round((pre_tokens - post_tokens) / pre_tokens * 100)
            result_text = (
                f"Compacted conversation — saved {pct_saved}% "
                f"({_format_tokens(pre_tokens)} → {_format_tokens(post_tokens)}).\n{hud_text}"
            )
        else:
            result_text = f"Conversation compacted.\n{hud_text}"

        if stream.is_active:
            await stream.append_text(result_text)
            await stream.stop()
        else:
            await client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=result_text,
            )
    except Exception:
        log.exception("Error during /compact for thread %s", thread_ts)
        error_text = "Failed to compact conversation. Try again later."
        if stream.is_active:
            await stream.append_text(error_text)
            await stream.stop()
        else:
            await client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=error_text,
            )


# ── Core message handling ────────────────────────────────────────────


async def _handle_query(
    *,
    user_query: str,
    channel: str,
    ts: str,
    thread_ts: str,
    say,
    client,
    ctx: SlackAppContext,
    repo_manager: Any = None,
    user_id: str | None = None,
    team_id: str | None = None,
    files: list[dict] | None = None,
) -> None:
    """Shared entry point for handling a user query from any Slack surface."""
    if not user_query:
        await say(
            text="Hey! Ask me a question and I'll search code, docs, and designs for you.",
            thread_ts=thread_ts,
        )
        return

    session_manager = get_session_manager()

    # /compact — lightweight SDK command, bypass full agent pipeline
    if user_query.strip().lower() in ("/compact", "compact"):
        if await session_manager.is_active(thread_ts):
            await client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text="A query is still running. Wait for it to finish before compacting.",
            )
            return
        await _handle_compact(
            channel=channel,
            thread_ts=thread_ts,
            client=client,
            ctx=ctx,
            user_id=user_id,
            team_id=team_id,
        )
        return

    if await session_manager.is_active(thread_ts):
        from open_agent_tag.common.interrupt import interrupt_manager

        interrupt_manager.set_interrupt(thread_ts, user_query, channel)
        log.info("Mid-execution interrupt queued for thread %s: %r", thread_ts, user_query[:80])
        try:
            await client.reactions_add(channel=channel, timestamp=ts, name=_HOURGLASS_REACTION)
        except Exception:
            log.debug("Failed to add hourglass reaction for interrupt")
        return

    if ctx.sdk_manager is None or ctx.mcp_server is None:
        log.error("SDK manager not initialized — ignoring query")
        return

    can_code = True
    if ctx.team_auth and user_id:
        can_code = ctx.team_auth.is_member(user_id)

    flags = parse_message_flags(user_query)
    clean_query = flags.raw_query or user_query

    has_images = False
    if files:
        annotation = _format_file_annotations(files)
        if annotation:
            clean_query = f"{annotation}\n\n---\n\n{clean_query}"
            has_images = any(f["mimetype"] in _IMAGE_MIME_TYPES for f in files)
            if has_images and not flags.model:
                flags.model = "sonnet"

    if not has_images and not flags.model and ctx.sdk_manager is not None:
        existing = ctx.sdk_manager.get_session(thread_ts)
        if existing and existing.model_override:
            from open_agent_tag.common.llm_settings import DEFAULT_VISION_MODEL

            if existing.model_override == DEFAULT_VISION_MODEL:
                log.info(
                    "No images in new message — clearing vision model override for %s",
                    thread_ts,
                )
                existing.model_override = None

    jam_match = _JAM_LINK_RE.search(clean_query)
    if jam_match and not clean_query.startswith("[BUG-FIX AUTOMATION]"):
        clean_query = _build_jam_bug_query(jam_match.group(0), clean_query)
        flags.model = "opus"

    if ts != thread_ts:
        thread_context = await _fetch_thread_context_for_reply(
            client, channel, thread_ts, ts, limit=10
        )
        if thread_context:
            clean_query = (
                f"**Thread Context:**\n\n{thread_context}\n\n---\n\n**Your task:** {clean_query}"
            )

    if flags.plan_mode and not can_code:
        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text=(
                "Plan mode is restricted to the engineering team. "
                "I'll run your query in read-only mode instead. "
                "Contact Galen to get added to @dept-engineering for full access."
            ),
        )
        flags.plan_mode = False

    is_proceed = False
    if flags.exit_plan:
        session = ctx.sdk_manager.get_session(thread_ts)
        if session is not None and session.plan_mode:
            plan_text = await _fetch_plan_by_walking_back(
                client, channel, thread_ts, ctx.bot_user_id
            )
            is_proceed = True
            await ctx.sdk_manager.cancel(thread_ts)

            if plan_text:
                clean_query = (
                    f"## Approved Plan\n\n{plan_text}\n\n---\n\n"
                    f"Implement this plan now.\n\n{clean_query}"
                )
            else:
                clean_query = "Plan approved. Proceed with implementation.\n\n" + clean_query
            flags.plan_mode = False

    # Resolve DB user + get-or-create Conversation for this Slack thread
    db_user_id: int | None = None
    conversation_id: int | None = None
    if ctx.session_factory and user_id:
        db_user_id, conversation_id = await _resolve_slack_conversation(
            client=client,
            slack_user_id=user_id,
            channel=channel,
            thread_ts=thread_ts,
            session_factory=ctx.session_factory,
        )

    loop_task = asyncio.create_task(
        _run_session_loop(
            initial_query=clean_query,
            session_manager=session_manager,
            flags=flags,
            channel=channel,
            thread_ts=thread_ts,
            bot_user_id=ctx.bot_user_id,
            config=ctx.config,
            client=client,
            sdk_manager=ctx.sdk_manager,
            mcp_server=ctx.mcp_server,
            worktree_root=ctx.worktree_manager.WORKTREE_ROOT if ctx.worktree_manager else None,
            worktree_manager=ctx.worktree_manager,
            is_proceed=is_proceed,
            repo_manager=repo_manager or ctx.repo_manager,
            can_code=can_code,
            conversation_id=conversation_id,
            db_user_id=db_user_id,
            session_store=ctx.session_store,
            session_factory=ctx.session_factory,
            recipient_team_id=team_id,
            recipient_user_id=user_id,
            title_generator=ctx.title_generator,
        )
    )
    session_manager.register_session(thread_ts, loop_task)


async def _enqueue_message(
    *,
    session_manager,
    user_query: str,
    channel: str,
    ts: str,
    thread_ts: str,
    user_id: str,
    client,
) -> None:
    queued_msg = QueuedMessage(
        text=user_query,
        user_id=user_id,
        ts=ts,
        channel=channel,
    )
    queue_size = await session_manager.enqueue(thread_ts, queued_msg)

    try:
        await client.reactions_add(channel=channel, timestamp=ts, name=_HOURGLASS_REACTION)
    except Exception:
        log.debug("Failed to add hourglass reaction")

    try:
        await client.chat_postEphemeral(
            channel=channel,
            user=user_id,
            text=f"Message queued (position: {queue_size})",
        )
    except Exception:
        log.debug("Failed to post ephemeral confirmation")


# ── Cancel via emoji reaction ────────────────────────────────────────


async def _handle_cancel_reaction(
    event: dict[str, Any],
    client,
    ctx: SlackAppContext,
) -> None:
    """Handle reaction to interrupt an active session."""
    item = event.get("item", {})
    channel = item.get("channel", "")
    message_ts = item.get("ts", "")

    if not message_ts or not channel:
        return

    if ctx.sdk_manager is None:
        return

    session_manager = get_session_manager()
    task = session_manager._active_tasks.get(message_ts)

    if task is None:
        try:
            result = await client.conversations_replies(channel=channel, ts=message_ts, limit=1)
            msgs = result.get("messages", [])
            if msgs:
                thread_ts = msgs[0].get("thread_ts", "")
                if thread_ts:
                    task = session_manager._active_tasks.get(thread_ts)
                    if task:
                        message_ts = thread_ts
        except Exception:
            log.debug("Failed to resolve thread_ts for reaction", exc_info=True)

    if task and not task.done():
        # Stop any active streaming plan box before cancelling the task.
        # current_stream is a ContextVar scoped to the agent task, so we use
        # the global registry to reach it from this handler's context.
        from open_agent_tag.handlers.stream_manager import get_active_stream

        stream = get_active_stream(message_ts)
        if stream and stream.is_active:
            try:
                await stream.stop()
            except Exception:
                log.debug("Failed to stop stream on cancel reaction", exc_info=True)

        task.cancel()
    else:
        return

    registry = QuestionRegistry.get_instance()
    pq = registry.remove(message_ts)
    if pq is not None and not pq.event.is_set():
        pq.skipped = True
        pq.event.set()

    await client.chat_postMessage(
        channel=channel,
        thread_ts=message_ts,
        text="⏹️ Open Agent Tag has been interrupted. You can continue the conversation by sending a new message.",
    )
