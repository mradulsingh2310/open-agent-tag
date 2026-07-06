"""Slack action handlers — plan buttons, feedback modal, question modals.

All functions accept a SlackAppContext instead of reading module-level globals.
"""

from __future__ import annotations

import asyncio
import json as _json
import logging
from datetime import datetime
from typing import Any

from open_agent_tag.common.flags import MessageFlags
from open_agent_tag.common.session import get_session_manager
from open_agent_tag.handlers.agent_runner import run_agent_session
from open_agent_tag.handlers.plan_buttons import (
    build_cancelled_blocks,
    build_feedback_modal,
    build_feedback_selected_blocks,
    build_feedback_submitted_blocks,
    build_proceed_selected_blocks,
)
from open_agent_tag.handlers.question_blocks import build_answered_blocks, build_question_modal
from open_agent_tag.handlers.question_registry import QuestionRegistry
from open_agent_tag.handlers.slack_context import SlackAppContext
from open_agent_tag.handlers.slack_helpers import _fetch_plan_from_thread

log = logging.getLogger("open_agent_tag.slack")


# ── Plan mode button actions ─────────────────────────────────────────


async def handle_plan_proceed(ack, body, client, ctx: SlackAppContext) -> None:
    await ack()
    if ctx.sdk_manager is None or ctx.mcp_server is None:
        return
    channel = body["channel"]["id"]
    thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]
    button_message_ts = body["message"]["ts"]
    user_id = body["user"]["id"]
    team_id = body.get("team", {}).get("id") or body.get("user", {}).get("team_id")

    can_code = True
    if ctx.team_auth and user_id:
        can_code = ctx.team_auth.is_member(user_id)

    if not can_code:
        await client.chat_postEphemeral(
            channel=channel,
            user=user_id,
            thread_ts=thread_ts,
            text=(
                "Plan mode is restricted to the engineering team. "
                "Contact Galen to get added to @dept-engineering for full access."
            ),
        )
        return

    try:
        await client.chat_update(
            channel=channel,
            ts=button_message_ts,
            text="Proceed selected",
            blocks=build_proceed_selected_blocks(),
        )
    except Exception:
        log.debug("Failed to update plan button message", exc_info=True)

    plan_text = await _fetch_plan_from_thread(client, channel, thread_ts, button_message_ts)
    if not plan_text:
        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text=":warning: Could not find the plan message. Please try again.",
        )
        return

    await ctx.sdk_manager.cancel(thread_ts)

    impl_query = f"## Approved Plan\n\n{plan_text}\n\n---\n\nImplement this plan now."

    session_manager = get_session_manager()
    task = asyncio.create_task(
        run_agent_session(
            user_query=impl_query,
            flags=MessageFlags(),
            channel=channel,
            thread_ts=thread_ts,
            bot_user_id=ctx.bot_user_id,
            config=ctx.config,
            client=client,
            session_manager=session_manager,
            sdk_manager=ctx.sdk_manager,
            mcp_server=ctx.mcp_server,
            worktree_root=ctx.worktree_manager.WORKTREE_ROOT if ctx.worktree_manager else None,
            worktree_manager=ctx.worktree_manager,
            is_proceed=True,
            repo_manager=ctx.repo_manager,
            can_code=can_code,
            session_store=ctx.session_store,
            recipient_team_id=team_id,
            recipient_user_id=user_id,
        )
    )
    session_manager.register_session(thread_ts, task)


async def handle_plan_feedback(ack, body, client, ctx: SlackAppContext) -> None:
    await ack()
    channel = body["channel"]["id"]
    thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]
    button_message_ts = body["message"]["ts"]

    try:
        await client.views_open(
            trigger_id=body["trigger_id"],
            view=build_feedback_modal(thread_ts, button_message_ts),
        )
    except Exception as exc:
        log.warning("Failed to open feedback modal: %s", exc)
        try:
            await client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=":warning: Couldn't open the feedback form — please click *Give Feedback* again.",
            )
        except Exception:
            log.debug("Failed to send modal retry hint", exc_info=True)
        return

    try:
        await client.chat_update(
            channel=channel,
            ts=button_message_ts,
            text="Give Feedback selected",
            blocks=build_feedback_selected_blocks(),
        )
    except Exception:
        log.debug("Failed to update plan button message", exc_info=True)


async def handle_plan_show(ack, body, client, ctx: SlackAppContext) -> None:
    await ack()
    if ctx.sdk_manager is None or ctx.mcp_server is None:
        return
    channel = body["channel"]["id"]
    thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]
    user_id = body["user"]["id"]

    can_code = True
    if ctx.team_auth and user_id:
        can_code = ctx.team_auth.is_member(user_id)

    if not can_code:
        await client.chat_postEphemeral(
            channel=channel,
            user=user_id,
            thread_ts=thread_ts,
            text=(
                "Plan mode is restricted to the engineering team. "
                "Contact Galen to get added to @dept-engineering for full access."
            ),
        )
        return

    session = ctx.sdk_manager.get_session(thread_ts)
    if session is None:
        return

    session_manager = get_session_manager()
    task = asyncio.create_task(
        run_agent_session(
            user_query="Present the updated plan incorporating the feedback.",
            flags=MessageFlags(plan_mode=True),
            channel=channel,
            thread_ts=thread_ts,
            bot_user_id=ctx.bot_user_id,
            config=ctx.config,
            client=client,
            session_manager=session_manager,
            sdk_manager=ctx.sdk_manager,
            mcp_server=ctx.mcp_server,
            worktree_root=ctx.worktree_manager.WORKTREE_ROOT if ctx.worktree_manager else None,
            repo_manager=ctx.repo_manager,
            can_code=can_code,
            session_store=ctx.session_store,
        )
    )
    session_manager.register_session(thread_ts, task)


async def handle_plan_cancel(ack, body, client, ctx: SlackAppContext) -> None:
    await ack()
    channel = body["channel"]["id"]
    thread_ts = body["message"].get("thread_ts") or body["message"]["ts"]
    button_message_ts = body["message"]["ts"]

    try:
        await client.chat_update(
            channel=channel,
            ts=button_message_ts,
            text="Cancelled",
            blocks=build_cancelled_blocks(),
        )
    except Exception:
        log.debug("Failed to update plan button message", exc_info=True)

    if ctx.sdk_manager:
        await ctx.sdk_manager.cancel(thread_ts)

    if ctx.worktree_manager:
        try:
            await ctx.worktree_manager.cleanup_task(thread_ts)
        except Exception:
            log.warning("Failed to cleanup worktrees for %s", thread_ts, exc_info=True)


# ── Plan feedback modal submission ───────────────────────────────────


async def handle_plan_feedback_modal(ack, body, client, ctx: SlackAppContext) -> None:
    await ack()

    view = body["view"]
    feedback_text = (
        view.get("state", {})
        .get("values", {})
        .get("feedback_block", {})
        .get("feedback_input", {})
        .get("value", "")
    )
    if not feedback_text:
        return

    metadata = _json.loads(view.get("private_metadata", "{}"))
    thread_ts = metadata.get("thread_ts", "")
    button_message_ts = metadata.get("button_message_ts", "")
    channel = body.get("user", {}).get("id", "")

    if not thread_ts:
        return

    if ctx.sdk_manager is None or ctx.mcp_server is None:
        return

    session = ctx.sdk_manager.get_session(thread_ts)
    if session is None:
        return

    from open_agent_tag.common.context import current_slack_context

    slack_ctx = current_slack_context.get(None)
    if slack_ctx:
        channel = slack_ctx.channel
    else:
        if ctx.session_store:
            try:
                stored = await ctx.session_store.lookup_by_thread_ts(thread_ts)
                # Channel is no longer stored in session_data; lookup unavailable here
            except Exception:
                pass

    if not channel:
        log.warning("Could not determine channel for feedback modal")
        return

    if button_message_ts:
        try:
            await client.chat_update(
                channel=channel,
                ts=button_message_ts,
                text=f"Feedback: {feedback_text}",
                blocks=build_feedback_submitted_blocks(feedback_text),
            )
        except Exception:
            log.debug("Failed to update button message with feedback", exc_info=True)

    user_id = body.get("user", {}).get("id", "")
    session_manager = get_session_manager()

    can_code = True
    if ctx.team_auth and user_id:
        can_code = ctx.team_auth.is_member(user_id)

    task = asyncio.create_task(
        run_agent_session(
            user_query=f"User feedback on the plan:\n\n{feedback_text}\n\nRevise the plan based on this feedback.",
            flags=MessageFlags(plan_mode=True),
            channel=channel,
            thread_ts=thread_ts,
            bot_user_id=ctx.bot_user_id,
            config=ctx.config,
            client=client,
            session_manager=session_manager,
            sdk_manager=ctx.sdk_manager,
            mcp_server=ctx.mcp_server,
            worktree_root=ctx.worktree_manager.WORKTREE_ROOT if ctx.worktree_manager else None,
            repo_manager=ctx.repo_manager,
            can_code=can_code,
            session_store=ctx.session_store,
        )
    )
    session_manager.register_session(thread_ts, task)


# ── Question action handlers ────────────────────────────────────────


async def handle_question_open_modal(ack, body, client, ctx: SlackAppContext) -> None:
    await ack()
    thread_ts = body["actions"][0]["value"]

    registry = QuestionRegistry.get_instance()
    pq = registry.get(thread_ts)

    if pq is None:
        # Process restarted — try to reconstruct from Slack message metadata
        message_ts = body["message"]["ts"]
        channel = body["channel"]["id"]
        try:
            history = await client.conversations_history(
                channel=channel,
                latest=message_ts,
                inclusive=True,
                limit=1,
            )
            messages = history.get("messages", [])
            msg_metadata = messages[0].get("metadata", {}) if messages else {}
            questions = msg_metadata.get("event_payload", {}).get("questions")
        except Exception:
            log.debug("Failed to fetch message metadata for restart recovery", exc_info=True)
            questions = None

        if not questions:
            # Old message pre-dating metadata support — silently bail
            return

        pq = registry.register(thread_ts, questions, message_ts, channel)
        pq.is_resumed = True

    metadata = {
        "thread_ts": pq.thread_ts,
        "channel": pq.channel,
        "message_ts": pq.message_ts,
    }
    modal = build_question_modal(pq.questions, metadata)

    try:
        await client.views_open(
            trigger_id=body["trigger_id"],
            view=modal,
        )
    except Exception as exc:
        log.warning("Failed to open question modal: %s", exc)
        try:
            channel = body.get("channel", {}).get("id") or pq.channel
            await client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=":warning: Couldn't open the form — please click *Answer Questions* again.",
            )
        except Exception:
            log.debug("Failed to send modal retry hint", exc_info=True)


async def handle_question_submit_modal(ack, body, client, view, ctx: SlackAppContext) -> None:
    await ack()

    meta = _json.loads(view["private_metadata"])
    thread_ts = meta["thread_ts"]
    channel = meta["channel"]
    message_ts = meta["message_ts"]

    registry = QuestionRegistry.get_instance()
    pq = registry.get(thread_ts)
    if pq is None:
        return

    state_values = view.get("state", {}).get("values", {})
    answers: dict[str, Any] = {}

    for idx in range(len(pq.questions)):
        block_id = f"question_block_{idx}"
        action_id = f"question_select_{idx}"
        other_block_id = f"question_other_block_{idx}"
        other_action_id = f"question_other_input_{idx}"

        block_state = state_values.get(block_id, {}).get(action_id, {})

        selected = block_state.get("selected_option")
        if selected:
            value = selected.get("value", "")
            if value == "__other__":
                other_state = state_values.get(other_block_id, {}).get(other_action_id, {})
                value = other_state.get("value", "Other")
            answers[str(idx)] = value
            continue

        selected_options = block_state.get("selected_options", [])
        if selected_options:
            values = []
            has_other = False
            for opt in selected_options:
                v = opt.get("value", "")
                if v == "__other__":
                    has_other = True
                else:
                    values.append(v)
            if has_other:
                other_state = state_values.get(other_block_id, {}).get(other_action_id, {})
                other_text = other_state.get("value", "Other")
                values.append(other_text)
            answers[str(idx)] = values
            continue

        other_state = state_values.get(other_block_id, {}).get(other_action_id, {})
        custom_text = other_state.get("value")
        if custom_text:
            answers[str(idx)] = custom_text
        else:
            answers[str(idx)] = None

    pq.answers = answers

    answered_blocks = build_answered_blocks(pq.questions, answers)
    try:
        await client.chat_update(
            channel=channel,
            ts=message_ts,
            text="Questions answered.",
            blocks=answered_blocks,
        )
    except Exception:
        log.debug("Failed to update question message", exc_info=True)

    pq.event.set()

    if pq.is_resumed:
        await _resume_with_answers(ctx, client, thread_ts, channel, pq.questions, answers)


async def handle_question_skip_modal(ack, body, client, view, ctx: SlackAppContext) -> None:
    await ack()

    meta = _json.loads(view["private_metadata"])
    thread_ts = meta["thread_ts"]
    channel = meta["channel"]
    message_ts = meta["message_ts"]

    registry = QuestionRegistry.get_instance()
    pq = registry.get(thread_ts)
    if pq is None:
        return

    pq.skipped = True

    answered_blocks = build_answered_blocks(pq.questions, {}, skipped=True)
    try:
        await client.chat_update(
            channel=channel,
            ts=message_ts,
            text="Questions skipped.",
            blocks=answered_blocks,
        )
    except Exception:
        log.debug("Failed to update skipped question message", exc_info=True)

    pq.event.set()

    if pq.is_resumed:
        await _resume_with_answers(
            ctx, client, thread_ts, channel, pq.questions, answers={}, skipped=True
        )


# ── Restart-resume helpers ───────────────────────────────────────────


async def _resume_with_answers(
    ctx: SlackAppContext,
    client: Any,
    thread_ts: str,
    channel: str,
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    *,
    skipped: bool = False,
) -> None:
    """Spawn a new agent session to handle answers after a process restart."""
    if skipped:
        answer_message = "The user skipped the questions. Continue with your best judgment."
    else:
        lines = ["Here are the answers to the questions that were pending:"]
        for idx, q in enumerate(questions):
            answer = answers.get(str(idx)) or "No answer"
            if isinstance(answer, list):
                answer = ", ".join(answer)
            lines.append(f"{idx + 1}. {q.get('header', '')}: {q.get('question', '')}")
            lines.append(f"   Answer: {answer}")
        lines.append("\nPlease continue your work using these answers.")
        answer_message = "\n".join(lines)

    session_record = None
    if ctx.session_store:
        try:
            session_record = await ctx.session_store.lookup_by_thread_ts(thread_ts)
        except Exception:
            pass

    if session_record is None:
        thread_context = await _fetch_thread_context(client, channel, thread_ts)
        answer_message = thread_context + "\n\n---\n\n" + answer_message

    session_manager = get_session_manager()
    task = asyncio.create_task(
        run_agent_session(
            user_query=answer_message,
            flags=MessageFlags(),
            channel=channel,
            thread_ts=thread_ts,
            bot_user_id=ctx.bot_user_id,
            config=ctx.config,
            client=client,
            session_manager=session_manager,
            sdk_manager=ctx.sdk_manager,
            mcp_server=ctx.mcp_server,
            worktree_root=ctx.worktree_manager.WORKTREE_ROOT if ctx.worktree_manager else None,
            worktree_manager=ctx.worktree_manager,
            repo_manager=ctx.repo_manager,
            session_store=ctx.session_store,
        )
    )
    session_manager.register_session(thread_ts, task)


async def _fetch_thread_context(client: Any, channel: str, thread_ts: str) -> str:
    """Fetch thread messages via Slack API and format as prior-context string."""
    try:
        resp = await client.conversations_replies(channel=channel, ts=thread_ts, limit=200)
    except Exception:
        return "[Could not fetch prior thread context]"
    messages = resp.get("messages", [])
    lines = ["[Prior conversation — reconstructed from Slack thread]"]
    for msg in messages:
        text = msg.get("text", "").strip()
        if not text:
            continue
        dt_str = datetime.fromtimestamp(float(msg.get("ts", "0"))).strftime("%Y-%m-%d %H:%M")
        lines.append(f"({dt_str}): {text}")
    return "\n".join(lines)
