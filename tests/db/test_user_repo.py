"""Integration tests for UserRepository."""

from __future__ import annotations

import pytest
import pytest_asyncio

from open_agent_tag.db.repositories.user_repo import UserRepository

pytestmark = pytest.mark.asyncio


async def test_create_user(db_session):
    repo = UserRepository(db_session)
    user = await repo.create(email="alice@example.com", display_name="Alice")

    assert user.id is not None
    assert user.email == "alice@example.com"
    assert user.display_name == "Alice"
    assert user.slack_user_id is None
    assert user.jumpcloud_sub is None
    assert user.created_at is not None
    assert user.updated_at is not None


async def test_get_by_email(db_session):
    repo = UserRepository(db_session)
    await repo.create(email="bob@example.com")

    found = await repo.get_by_email("bob@example.com")
    assert found is not None
    assert found.email == "bob@example.com"

    not_found = await repo.get_by_email("nobody@example.com")
    assert not_found is None


async def test_get_by_id(db_session):
    repo = UserRepository(db_session)
    user = await repo.create(email="charlie@example.com")

    found = await repo.get_by_id(user.id)
    assert found is not None
    assert found.email == "charlie@example.com"

    not_found = await repo.get_by_id(999999999)
    assert not_found is None


async def test_get_by_slack_id(db_session):
    repo = UserRepository(db_session)
    await repo.create(email="dave@example.com", slack_user_id="U12345")

    found = await repo.get_by_slack_id("U12345")
    assert found is not None
    assert found.email == "dave@example.com"

    not_found = await repo.get_by_slack_id("U99999")
    assert not_found is None


async def test_create_or_get_idempotent(db_session):
    repo = UserRepository(db_session)

    user1, created1 = await repo.create_or_get_by_email("eve@example.com", display_name="Eve")
    assert created1 is True
    assert user1.display_name == "Eve"

    user2, created2 = await repo.create_or_get_by_email("eve@example.com", display_name="Eve2")
    assert created2 is False
    assert user2.id == user1.id
    # Original display_name is preserved (not overwritten)
    assert user2.display_name == "Eve"


async def test_link_slack_id(db_session):
    repo = UserRepository(db_session)
    user = await repo.create(email="frank@example.com")
    assert user.slack_user_id is None

    updated = await repo.link_slack_id(user.id, "UFRANK")
    assert updated.slack_user_id == "UFRANK"


async def test_link_jumpcloud_sub(db_session):
    repo = UserRepository(db_session)
    user = await repo.create(email="grace@example.com")
    assert user.jumpcloud_sub is None

    updated = await repo.link_jumpcloud_sub(user.id, "jc-sub-grace")
    assert updated.jumpcloud_sub == "jc-sub-grace"


async def test_link_slack_id_user_not_found(db_session):
    repo = UserRepository(db_session)
    with pytest.raises(ValueError, match="not found"):
        await repo.link_slack_id(999999999, "UFOO")


async def test_link_jumpcloud_sub_user_not_found(db_session):
    repo = UserRepository(db_session)
    with pytest.raises(ValueError, match="not found"):
        await repo.link_jumpcloud_sub(999999999, "jc-sub-foo")
