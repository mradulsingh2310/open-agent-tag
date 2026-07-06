"""Integration tests for MessageRepository."""

from __future__ import annotations

import json

import pytest

from open_agent_tag.db.models.enums import (
    ConversationSource,
    MessageRole,
    MessageType,
)
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.message_repo import MessageRepository

pytestmark = pytest.mark.asyncio


async def test_create_message(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    msg = await msg_repo.create_message(
        conversation_id=conv.id,
        role=MessageRole.USER,
        sequence=1,
        msg_type=MessageType.TEXT,
        user_id=user.id,
        text="Hello, world!",
    )
    assert msg.id is not None
    assert msg.sequence == 1
    assert msg.role == MessageRole.USER
    assert msg.type == MessageType.TEXT
    assert msg.text == "Hello, world!"
    assert msg.user_id == user.id


async def test_get_conversation_history(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    for seq in range(1, 4):
        role = MessageRole.USER if seq % 2 == 1 else MessageRole.ASSISTANT
        await msg_repo.create_message(
            conversation_id=conv.id,
            role=role,
            sequence=seq,
            msg_type=MessageType.TEXT,
            user_id=user.id,
            text=f"Message {seq}",
        )

    history = await msg_repo.get_conversation_history(conv.id)
    assert len(history) == 3
    assert history[0].sequence == 1
    assert history[2].sequence == 3
    assert history[0].text == "Message 1"


async def test_cursor_pagination(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    for seq in range(1, 6):
        await msg_repo.create_message(
            conversation_id=conv.id,
            role=MessageRole.USER,
            sequence=seq,
            msg_type=MessageType.TEXT,
            user_id=user.id,
        )

    # Get the latest 2, returned oldest -> newest for rendering.
    page1 = await msg_repo.get_conversation_history(conv.id, limit=2)
    assert len(page1) == 2
    assert page1[0].sequence == 4
    assert page1[1].sequence == 5

    # Get messages before seq 5 with limit 2
    page2 = await msg_repo.get_conversation_history(conv.id, limit=2, before_sequence=5)
    assert len(page2) == 2
    assert page2[0].sequence == 3
    assert page2[1].sequence == 4


async def test_update_tool_message(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)
    await msg_repo.create_message(
        conversation_id=conv.id,
        role=MessageRole.ASSISTANT,
        sequence=1,
        msg_type=MessageType.TOOL,
        user_id=user.id,
        text=json.dumps({"call_id": "call_abc", "name": "read_file", "status": "running"}),
        call_id="call_abc",
    )

    updated = await msg_repo.update_tool_message(
        conv.id, "call_abc", {"status": "completed", "result": "file contents"}
    )
    assert updated is not None
    data = json.loads(updated.text)
    assert data["status"] == "completed"
    assert data["result"] == "file contents"
    assert data["name"] == "read_file"  # original data preserved

    # Non-existent call_id
    not_found = await msg_repo.update_tool_message(conv.id, "call_xyz", {})
    assert not_found is None


async def test_get_next_sequence(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    # Empty conversation
    seq = await msg_repo.get_next_sequence(conv.id)
    assert seq == 1

    await msg_repo.create_message(
        conversation_id=conv.id,
        role=MessageRole.USER,
        sequence=1,
        msg_type=MessageType.TEXT,
        user_id=user.id,
    )
    seq = await msg_repo.get_next_sequence(conv.id)
    assert seq == 2


async def test_update_message_metadata(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)
    msg = await msg_repo.create_message(
        conversation_id=conv.id,
        role=MessageRole.ASSISTANT,
        sequence=1,
        msg_type=MessageType.TEXT,
        user_id=user.id,
    )
    assert msg.metadata_ is None

    updated = await msg_repo.update_message_metadata(msg.id, {"tokens": 150, "cost": 0.003})
    assert updated.metadata_ == {"tokens": 150, "cost": 0.003}


async def test_sequence_ordering(db_session, user_factory):
    """Verify messages come back in sequence order."""
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    # Insert out of order
    await msg_repo.create_message(
        conversation_id=conv.id, role=MessageRole.ASSISTANT, sequence=3,
        msg_type=MessageType.TEXT, user_id=user.id,
    )
    await msg_repo.create_message(
        conversation_id=conv.id, role=MessageRole.USER, sequence=1,
        msg_type=MessageType.TEXT, user_id=user.id,
    )
    await msg_repo.create_message(
        conversation_id=conv.id, role=MessageRole.ASSISTANT, sequence=2,
        msg_type=MessageType.TEXT, user_id=user.id,
    )

    history = await msg_repo.get_conversation_history(conv.id)
    assert [m.sequence for m in history] == [1, 2, 3]
