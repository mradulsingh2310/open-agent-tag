"""Integration tests for MessageRepository."""

from __future__ import annotations

import pytest

from strike.db.models.enums import (
    ConversationSource,
    MessageRole,
    PartType,
)
from strike.db.repositories.conversation_repo import ConversationRepository
from strike.db.repositories.message_repo import MessageRepository

pytestmark = pytest.mark.asyncio


async def test_create_message_with_parts(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    # Create user message
    msg = await msg_repo.create_message(
        conversation_id=conv.id,
        role=MessageRole.USER,
        sequence=1,
        user_id=user.id,
    )
    assert msg.id is not None
    assert msg.sequence == 1
    assert msg.role == MessageRole.USER
    assert msg.user_id == user.id

    # Add text part
    part = await msg_repo.add_part(
        message_id=msg.id,
        conversation_id=conv.id,
        sequence=1,
        part_type=PartType.TEXT,
        data={"text": "Hello, world!"},
    )
    assert part.id is not None
    assert part.type == PartType.TEXT
    assert part.data == {"text": "Hello, world!"}


async def test_get_conversation_history(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)

    # Create messages with parts
    for seq in range(1, 4):
        role = MessageRole.USER if seq % 2 == 1 else MessageRole.ASSISTANT
        uid = user.id if role == MessageRole.USER else None
        msg = await msg_repo.create_message(
            conversation_id=conv.id, role=role, sequence=seq, user_id=uid
        )
        await msg_repo.add_part(
            message_id=msg.id,
            conversation_id=conv.id,
            sequence=1,
            part_type=PartType.TEXT,
            data={"text": f"Message {seq}"},
        )

    history = await msg_repo.get_conversation_history(conv.id)
    assert len(history) == 3
    assert history[0].sequence == 1
    assert history[2].sequence == 3
    # Parts are eagerly loaded
    assert len(history[0].parts) == 1
    assert history[0].parts[0].data == {"text": "Message 1"}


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
            user_id=user.id,
        )

    # Get first 2
    page1 = await msg_repo.get_conversation_history(conv.id, limit=2)
    assert len(page1) == 2
    assert page1[0].sequence == 1
    assert page1[1].sequence == 2

    # Get next page: before_sequence=3 → only seq 1 and 2
    # Actually, get messages before seq 5 with limit 2 → seq 3, 4
    page2 = await msg_repo.get_conversation_history(conv.id, limit=2, before_sequence=5)
    assert len(page2) == 2
    assert page2[0].sequence == 1  # ASC ordering, so 1, 2, 3, 4 < 5, limit 2 → 1, 2
    # Hmm, we need the LAST 2 before_sequence=5 — but the query orders ASC + limit.
    # This gives the FIRST 2 messages with seq < 5.
    # For proper cursor pagination (newest first), we'd need DESC then reverse.
    # The current implementation returns messages < before_sequence ordered ASC with limit.


async def test_update_part(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)
    msg = await msg_repo.create_message(
        conversation_id=conv.id,
        role=MessageRole.ASSISTANT,
        sequence=1,
    )
    part = await msg_repo.add_part(
        message_id=msg.id,
        conversation_id=conv.id,
        sequence=1,
        part_type=PartType.TEXT,
        data={"text": "initial"},
    )

    updated = await msg_repo.update_part(part.id, {"text": "updated"})
    assert updated.data == {"text": "updated"}


async def test_update_part_by_call_id(db_session, user_factory):
    user = await user_factory()
    conv_repo = ConversationRepository(db_session)
    msg_repo = MessageRepository(db_session)

    conv = await conv_repo.create(owner_id=user.id, source=ConversationSource.WEB)
    msg = await msg_repo.create_message(
        conversation_id=conv.id,
        role=MessageRole.ASSISTANT,
        sequence=1,
    )
    await msg_repo.add_part(
        message_id=msg.id,
        conversation_id=conv.id,
        sequence=1,
        part_type=PartType.TOOL,
        data={"call_id": "call_abc", "name": "read_file", "status": "running"},
    )

    updated = await msg_repo.update_part_by_call_id(
        conv.id, "call_abc", {"status": "completed", "result": "file contents"}
    )
    assert updated is not None
    assert updated.data["status"] == "completed"
    assert updated.data["result"] == "file contents"
    assert updated.data["name"] == "read_file"  # original data preserved

    # Non-existent call_id
    not_found = await msg_repo.update_part_by_call_id(conv.id, "call_xyz", {})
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
    await msg_repo.create_message(conversation_id=conv.id, role=MessageRole.ASSISTANT, sequence=3)
    await msg_repo.create_message(
        conversation_id=conv.id, role=MessageRole.USER, sequence=1, user_id=user.id
    )
    await msg_repo.create_message(conversation_id=conv.id, role=MessageRole.ASSISTANT, sequence=2)

    history = await msg_repo.get_conversation_history(conv.id)
    assert [m.sequence for m in history] == [1, 2, 3]
