"""Integration tests for ConversationRepository."""

from __future__ import annotations

import pytest

from open_agent_tag.db.models.enums import (
    AccessRole,
    ConversationSource,
    ConversationStatus,
)
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.user_repo import UserRepository

pytestmark = pytest.mark.asyncio


async def test_create_conversation_auto_owner_access(db_session, user_factory):
    user = await user_factory()
    repo = ConversationRepository(db_session)

    conv = await repo.create(owner_id=user.id, source=ConversationSource.WEB, title="Test")

    assert conv.id is not None
    assert conv.owner_id == user.id
    assert conv.title == "Test"
    assert conv.source == ConversationSource.WEB
    assert conv.status == ConversationStatus.ACTIVE

    # Verify owner access was auto-created
    role = await repo.check_access(conv.id, user.id)
    assert role == AccessRole.OWNER


async def test_list_for_user_owned(db_session, user_factory):
    user = await user_factory()
    repo = ConversationRepository(db_session)

    await repo.create(owner_id=user.id, source=ConversationSource.WEB, title="Conv1")
    await repo.create(owner_id=user.id, source=ConversationSource.WEB, title="Conv2")

    convs = await repo.list_for_user(user.id)
    assert len(convs) == 2
    titles = {c.title for c in convs}
    assert titles == {"Conv1", "Conv2"}


async def test_list_for_user_shared(db_session, user_factory):
    owner = await user_factory()
    participant = await user_factory()
    repo = ConversationRepository(db_session)

    conv = await repo.create(owner_id=owner.id, source=ConversationSource.WEB, title="Shared")
    await repo.add_participant(conv.id, participant.id)

    # Owner sees it
    owner_convs = await repo.list_for_user(owner.id)
    assert len(owner_convs) == 1

    # Participant sees it too
    participant_convs = await repo.list_for_user(participant.id)
    assert len(participant_convs) == 1
    assert participant_convs[0].id == conv.id


async def test_list_for_user_does_not_see_others(db_session, user_factory):
    user1 = await user_factory()
    user2 = await user_factory()
    repo = ConversationRepository(db_session)

    await repo.create(owner_id=user1.id, source=ConversationSource.WEB)

    convs = await repo.list_for_user(user2.id)
    assert len(convs) == 0


async def test_delete_cascades(db_session, user_factory):
    user = await user_factory()
    repo = ConversationRepository(db_session)

    conv = await repo.create(owner_id=user.id, source=ConversationSource.WEB)
    conv_id = conv.id

    await repo.delete(conv_id)

    assert await repo.get_by_id(conv_id) is None
    # Owner access should be gone too
    assert await repo.check_access(conv_id, user.id) is None


async def test_check_access_no_access(db_session, user_factory):
    owner = await user_factory()
    stranger = await user_factory()
    repo = ConversationRepository(db_session)

    conv = await repo.create(owner_id=owner.id, source=ConversationSource.WEB)

    role = await repo.check_access(conv.id, stranger.id)
    assert role is None


async def test_add_and_remove_participant(db_session, user_factory):
    owner = await user_factory()
    participant = await user_factory()
    repo = ConversationRepository(db_session)

    conv = await repo.create(owner_id=owner.id, source=ConversationSource.WEB)

    # Add participant
    access = await repo.add_participant(conv.id, participant.id)
    assert access.role == AccessRole.PARTICIPANT

    role = await repo.check_access(conv.id, participant.id)
    assert role == AccessRole.PARTICIPANT

    # Remove participant
    await repo.remove_participant(conv.id, participant.id)
    role = await repo.check_access(conv.id, participant.id)
    assert role is None


async def test_remove_participant_cannot_remove_owner(db_session, user_factory):
    owner = await user_factory()
    repo = ConversationRepository(db_session)

    conv = await repo.create(owner_id=owner.id, source=ConversationSource.WEB)

    # Attempt to remove owner — should be a no-op
    await repo.remove_participant(conv.id, owner.id)

    # Owner access should still exist
    role = await repo.check_access(conv.id, owner.id)
    assert role == AccessRole.OWNER


async def test_update_title(db_session, user_factory):
    user = await user_factory()
    repo = ConversationRepository(db_session)

    conv = await repo.create(owner_id=user.id, source=ConversationSource.WEB)
    assert conv.title is None

    updated = await repo.update_title(conv.id, "New Title")
    assert updated.title == "New Title"


async def test_update_status(db_session, user_factory):
    user = await user_factory()
    repo = ConversationRepository(db_session)

    conv = await repo.create(owner_id=user.id, source=ConversationSource.WEB)
    assert conv.status == ConversationStatus.ACTIVE

    updated = await repo.update_status(conv.id, ConversationStatus.ARCHIVED)
    assert updated.status == ConversationStatus.ARCHIVED


async def test_get_by_slack_thread(db_session, user_factory):
    user = await user_factory()
    repo = ConversationRepository(db_session)

    await repo.create(
        owner_id=user.id,
        source=ConversationSource.SLACK,
        slack_channel_id="C123",
        slack_thread_ts="1234567890.123456",
    )

    found = await repo.get_by_slack_thread("C123", "1234567890.123456")
    assert found is not None
    assert found.source == ConversationSource.SLACK

    not_found = await repo.get_by_slack_thread("C999", "9999999999.999999")
    assert not_found is None


async def test_list_for_user_pagination(db_session, user_factory):
    user = await user_factory()
    repo = ConversationRepository(db_session)

    for i in range(5):
        await repo.create(owner_id=user.id, source=ConversationSource.WEB, title=f"Conv{i}")

    # First page: no cursor
    page1 = await repo.list_for_user(user.id, limit=2)
    assert len(page1) == 2

    # Second page: use cursor from last item of page1
    last = page1[-1]
    page2 = await repo.list_for_user(
        user.id, limit=2, cursor_updated_at=last.updated_at, cursor_id=last.id
    )
    assert len(page2) == 2

    # Third page: use cursor from last item of page2
    last = page2[-1]
    page3 = await repo.list_for_user(
        user.id, limit=2, cursor_updated_at=last.updated_at, cursor_id=last.id
    )
    assert len(page3) == 1
