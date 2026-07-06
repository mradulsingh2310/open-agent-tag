"""Real Slack E2E integration test for the transport-agnostic agent runner.

Proves that the Phase 2A extraction didn't break the Slack pipeline:
  - run_agent() yields the expected event types (TextDelta, Result)
  - The Slack consumer (run_agent_session) posts a real message to Slack
  - The message appears in channel C0ADN50RBL6

Requirements to run:
  - SLACK_BOT_TOKEN set in .env (xoxb-...)
  - ANTHROPIC_API_KEY set in .env
  - `claude` CLI available (used by the SDK)

Run with:
    uv run pytest tests/e2e/test_slack_e2e.py -m e2e -v

Skipped automatically unless -m e2e is passed.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import structlog
from dotenv import load_dotenv
from slack_sdk.web.async_client import AsyncWebClient

load_dotenv()

log = structlog.get_logger("tests.e2e.slack")

# ── Constants ─────────────────────────────────────────────────────────────────

E2E_TEST_CHANNEL = "C0ADN50RBL6"
E2E_SIMPLE_QUERY = "Reply with exactly three words: hello from open_agent_tag"
E2E_RESPONSE_POLL_SECONDS = 120
E2E_RESPONSE_POLL_INTERVAL = 3


# ── Helpers ───────────────────────────────────────────────────────────────────


def _require_env(key: str) -> str:
    val = os.environ.get(key, "")
    if not val:
        pytest.skip(f"Environment variable {key} is not set — skipping E2E test")
    return val


def _make_minimal_config():
    """Minimal Settings-like mock for the runner."""
    cfg = MagicMock()
    cfg.claude_model = "claude-haiku-4-5-20251001"
    cfg.proxy_port = 8082
    cfg.anthropic_api_key = _require_env("ANTHROPIC_API_KEY")
    cfg.lsp_enabled = False
    cfg.lsp_plugin_dirs = []
    cfg.sandbox_enabled = False
    cfg.model_pricing = {}
    cfg.session_ttl_days = 30
    return cfg


async def _poll_for_reply(
    client: AsyncWebClient,
    channel: str,
    thread_ts: str,
    bot_user_id: str,
    timeout_seconds: int = E2E_RESPONSE_POLL_SECONDS,
    interval: float = E2E_RESPONSE_POLL_INTERVAL,
) -> dict | None:
    """Poll the Slack thread for a bot reply. Returns the message dict or None."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        result = await client.conversations_replies(
            channel=channel,
            ts=thread_ts,
            limit=20,
        )
        messages = result.get("messages", [])
        # Skip the first message (the query itself) and look for bot replies
        for msg in messages[1:]:
            if msg.get("bot_id") or msg.get("user") == bot_user_id:
                return msg
        await asyncio.sleep(interval)
    return None


# ── Test: runner yields typed events ─────────────────────────────────────────


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_runner_yields_text_delta_and_result():
    """run_agent() with a trivial query yields TextDelta + Result events.

    This test doesn't touch Slack at all — it just runs the transport-agnostic
    runner directly and verifies the event stream is correct.
    """
    from open_agent_tag.agents.events import Error, Result, TextDelta
    from open_agent_tag.agents.runner import run_agent
    from open_agent_tag.agents.sdk_session import SDKSessionManager
    from open_agent_tag.common.flags import MessageFlags
    from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore

    _require_env("ANTHROPIC_API_KEY")

    # Minimal MCP server (no tools — just connectivity)
    mcp_server = MagicMock()
    mcp_server.name = "open-agent-tag-e2e"

    # Mock session store for E2E (no PostgreSQL in E2E context)
    store = MagicMock(spec=PostgresSessionStore)
    store.lookup_by_thread_ts = AsyncMock(return_value=None)
    store.lookup_by_conversation_id = AsyncMock(return_value=None)
    store.upsert = AsyncMock()

    sdk_manager = SDKSessionManager(session_store=store)
    config = _make_minimal_config()
    flags = MessageFlags()

    session_id = f"e2e_runner_{int(time.time())}"

    log.info("e2e.runner.start", session_id=session_id)

    collected_events = []
    try:
        async for event in run_agent(
            user_query=E2E_SIMPLE_QUERY,
            flags=flags,
            config=config,
            sdk_manager=sdk_manager,
            mcp_server=mcp_server,
            session_id=session_id,
        ):
            log.info("e2e.runner.event", event_type=event.type, session_id=session_id)
            collected_events.append(event)

            # Safety: stop after getting a Result
            if isinstance(event, Result):
                break

    finally:
        await sdk_manager.close_all()

    # --- Assertions ---
    event_types = [e.type.value for e in collected_events]
    log.info("e2e.runner.complete", events=event_types, session_id=session_id)

    # Must not be an error
    errors = [e for e in collected_events if isinstance(e, Error)]
    assert not errors, f"Runner yielded errors: {[e.message for e in errors]}"

    # Must have at least one TextDelta
    text_deltas = [e for e in collected_events if isinstance(e, TextDelta)]
    assert text_deltas, f"No TextDelta events received. Got: {event_types}"

    # Must have a Result event
    results = [e for e in collected_events if isinstance(e, Result)]
    assert results, f"No Result event received. Got: {event_types}"

    # Verify result has sensible data
    result = results[0]
    assert result.context_tokens > 0, "Result should have non-zero context_tokens"
    assert result.round_count >= 1, "Result should have at least one round"

    # Verify we got some text
    full_text = "".join(e.text for e in text_deltas)
    assert len(full_text) > 3, f"TextDelta output too short: {full_text!r}"

    log.info(
        "e2e.runner.assertions_passed",
        text_preview=full_text[:100],
        context_tokens=result.context_tokens,
        cost_usd=result.total_cost_usd,
        session_id=session_id,
    )


# ── Test: full Slack pipeline posts a real message ────────────────────────────


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_slack_consumer_posts_real_message():
    """run_agent_session() posts a real message to Slack channel C0ADN50RBL6.

    Full pipeline test:
      1. Posts the test query to the Slack thread
      2. Calls run_agent_session() (the Slack consumer)
      3. Polls for the bot reply in the thread
      4. Asserts the reply appeared and contains text
    """
    from open_agent_tag.agents.sdk_session import SDKSessionManager
    from open_agent_tag.common.flags import MessageFlags
    from open_agent_tag.common.session import get_session_manager
    from open_agent_tag.db.repositories.session_data_repo import PostgresSessionStore
    from open_agent_tag.handlers.agent_runner import run_agent_session

    bot_token = _require_env("SLACK_BOT_TOKEN")
    _require_env("ANTHROPIC_API_KEY")

    slack_client = AsyncWebClient(token=bot_token)

    # Get bot user ID
    auth = await slack_client.auth_test()
    bot_user_id: str = auth["user_id"]
    log.info("e2e.slack.auth", bot_user_id=bot_user_id)

    # Post the test query as a new thread
    post_resp = await slack_client.chat_postMessage(
        channel=E2E_TEST_CHANNEL,
        text=f"[E2E TEST] {E2E_SIMPLE_QUERY}",
    )
    assert post_resp["ok"], f"Failed to post test query: {post_resp}"
    thread_ts: str = post_resp["ts"]
    log.info("e2e.slack.query_posted", thread_ts=thread_ts, channel=E2E_TEST_CHANNEL)

    # Minimal MCP server (no tools needed for a simple text query)
    mcp_server = MagicMock()
    mcp_server.name = "open-agent-tag-e2e"

    # Mock session store for E2E (no PostgreSQL in E2E context)
    store = MagicMock(spec=PostgresSessionStore)
    store.lookup_by_thread_ts = AsyncMock(return_value=None)
    store.lookup_by_conversation_id = AsyncMock(return_value=None)
    store.upsert = AsyncMock()

    sdk_manager = SDKSessionManager(session_store=store)
    config = _make_minimal_config()
    flags = MessageFlags()

    # Session manager (the async task tracker)
    session_manager = get_session_manager()

    try:
        log.info("e2e.slack.running_session", thread_ts=thread_ts)
        await run_agent_session(
            user_query=E2E_SIMPLE_QUERY,
            flags=flags,
            channel=E2E_TEST_CHANNEL,
            thread_ts=thread_ts,
            bot_user_id=bot_user_id,
            config=config,
            client=slack_client,
            session_manager=session_manager,
            sdk_manager=sdk_manager,
            mcp_server=mcp_server,
            can_code=False,  # read-only for E2E safety
            session_store=store,
        )
    finally:
        await sdk_manager.close_all()

    # Poll for the reply in the thread
    log.info("e2e.slack.polling_for_reply", thread_ts=thread_ts)
    reply = await _poll_for_reply(
        client=slack_client,
        channel=E2E_TEST_CHANNEL,
        thread_ts=thread_ts,
        bot_user_id=bot_user_id,
        timeout_seconds=30,  # After run_agent_session returns, reply should be immediate
        interval=1,
    )

    # --- Assertions ---
    assert reply is not None, (
        f"No bot reply found in thread {thread_ts} within the poll window. "
        "run_agent_session completed but deliver_response may have failed."
    )

    reply_text: str = reply.get("text", "")
    log.info(
        "e2e.slack.reply_received",
        thread_ts=thread_ts,
        reply_text_preview=reply_text[:200],
    )

    assert len(reply_text) > 3, f"Reply text too short: {reply_text!r}"
    # The query asks for a 3-word reply — at minimum there should be some words
    assert reply_text.strip(), "Reply text is empty"

    log.info("e2e.slack.assertions_passed", thread_ts=thread_ts)


# ── Test: runner event types are complete and correct ─────────────────────────


def test_event_types_are_defined():
    """Smoke test — all RunnerEvent subclasses are importable and have correct types."""
    from open_agent_tag.agents.events import (
        Error,
        Result,
        RunnerEventType,
        SubagentSpawn,
        TextDelta,
        ToolEnd,
        ToolStart,
    )

    assert TextDelta.model_fields["type"].default == RunnerEventType.TEXT_DELTA
    assert ToolStart.model_fields["type"].default == RunnerEventType.TOOL_START
    assert ToolEnd.model_fields["type"].default == RunnerEventType.TOOL_END
    assert SubagentSpawn.model_fields["type"].default == RunnerEventType.SUBAGENT_SPAWN
    assert Result.model_fields["type"].default == RunnerEventType.RESULT
    assert Error.model_fields["type"].default == RunnerEventType.ERROR


def test_text_delta_instantiation():
    """TextDelta can be instantiated and serialized."""
    from open_agent_tag.agents.events import TextDelta

    event = TextDelta(text="hello world", subagent_name="")
    assert event.text == "hello world"
    assert event.subagent_name == ""
    d = event.model_dump()
    assert d["type"] == "text_delta"
    assert d["text"] == "hello world"


def test_result_instantiation():
    """Result event carries cost and token data."""
    from open_agent_tag.agents.events import Result

    event = Result(
        context_tokens=5000,
        total_cost_usd=0.0015,
        round_count=2,
        last_model="claude-haiku-4-5-20251001",
        hud_text="ctx 5% | $0.0015 | 2 turns",
    )
    assert event.context_tokens == 5000
    assert event.total_cost_usd == 0.0015
    d = event.model_dump()
    assert d["type"] == "result"


def test_error_instantiation():
    """Error event carries message and recoverability."""
    from open_agent_tag.agents.events import Error

    event = Error(message="something went wrong", recoverable=True)
    assert event.recoverable is True
    d = event.model_dump()
    assert d["type"] == "error"
