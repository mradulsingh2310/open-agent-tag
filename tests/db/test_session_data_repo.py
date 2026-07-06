"""Integration tests for SessionDataRepository and PostgresSessionStore."""

from __future__ import annotations

import pytest

from open_agent_tag.db.models.enums import ConversationSource
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.session_data_repo import SessionDataRepository

pytestmark = pytest.mark.asyncio


async def test_upsert_insert(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    sd_repo = SessionDataRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    session_data = await sd_repo.upsert(
        conversation_id=conv.id,
        sdk_session_id="sdk-abc-123",
        worktree_path="/tmp/worktree",
        model="opus",
        plan_mode=True,
        can_code=False,
    )
    assert session_data.conversation_id == conv.id
    assert session_data.sdk_session_id == "sdk-abc-123"
    assert session_data.worktree_path == "/tmp/worktree"
    assert session_data.model == "opus"
    assert session_data.plan_mode is True
    assert session_data.can_code is False


async def test_upsert_update(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    sd_repo = SessionDataRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    # First insert
    await sd_repo.upsert(
        conversation_id=conv.id,
        sdk_session_id="sdk-v1",
        model="sonnet",
    )

    # Update via upsert
    updated = await sd_repo.upsert(
        conversation_id=conv.id,
        sdk_session_id="sdk-v2",
        model="opus",
        plan_mode=True,
    )
    assert updated.sdk_session_id == "sdk-v2"
    assert updated.model == "opus"
    assert updated.plan_mode is True


async def test_get_by_conversation_id(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    sd_repo = SessionDataRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)
    await sd_repo.upsert(
        conversation_id=conv.id,
        sdk_session_id="sdk-lookup",
    )

    record = await sd_repo.get_by_conversation_id(conv.id)
    assert record is not None
    assert record.sdk_session_id == "sdk-lookup"
    assert record.conversation_id == conv.id


async def test_get_by_thread_ts(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    sd_repo = SessionDataRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.SLACK)
    await sd_repo.upsert(
        conversation_id=conv.id,
        sdk_session_id="sdk-slack",
        thread_ts="1710000000.000100",
    )

    record = await sd_repo.get_by_thread_ts("1710000000.000100")
    assert record is not None
    assert record.sdk_session_id == "sdk-slack"
    assert record.thread_ts == "1710000000.000100"


async def test_get_nonexistent(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    sd_repo = SessionDataRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    record = await sd_repo.get_by_conversation_id(conv.id)
    assert record is None


async def test_upsert_preserves_thread_ts_when_not_provided(db_session, user_factory):
    """When upsert is called without thread_ts, it should not overwrite existing."""
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    sd_repo = SessionDataRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.SLACK)

    # Insert with thread_ts
    await sd_repo.upsert(
        conversation_id=conv.id,
        sdk_session_id="sdk-1",
        thread_ts="1710000000.000200",
    )

    # Update without thread_ts
    await sd_repo.upsert(
        conversation_id=conv.id,
        sdk_session_id="sdk-2",
    )

    record = await sd_repo.get_by_conversation_id(conv.id)
    assert record is not None
    assert record.sdk_session_id == "sdk-2"
    # thread_ts should be preserved from original insert
    assert record.thread_ts == "1710000000.000200"
