"""User repository — CRUD operations for the users table."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from open_agent_tag.db.models.user import User


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_by_github_login(self, github_login: str) -> User | None:
        """Best-effort lookup: match a GitHub login to a Open Agent Tag user by email prefix.

        Tries email patterns: {login}@%, since most orgs use the same
        username across GitHub and their email domain.
        Returns None if no match found.
        """
        stmt = select(User).where(User.email.ilike(f"{github_login}@%"))
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(
        self,
        email: str,
        display_name: str | None = None,
        slack_user_id: str | None = None,
        jumpcloud_sub: str | None = None,
    ) -> User:
        user = User(
            email=email,
            display_name=display_name,
            slack_user_id=slack_user_id,
            jumpcloud_sub=jumpcloud_sub,
        )
        self.session.add(user)
        await self.session.flush()
        return user

    async def get_by_id(self, user_id: int) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(User.email == email)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_slack_id(self, slack_user_id: str) -> User | None:
        stmt = select(User).where(User.slack_user_id == slack_user_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_jumpcloud_sub(self, sub: str) -> User | None:
        stmt = select(User).where(User.jumpcloud_sub == sub)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_or_get_by_email(
        self,
        email: str,
        display_name: str | None = None,
        slack_user_id: str | None = None,
        jumpcloud_sub: str | None = None,
    ) -> tuple[User, bool]:
        """Return ``(user, created)``.  If the user already exists, return it."""
        existing = await self.get_by_email(email)
        if existing is not None:
            return existing, False
        user = await self.create(
            email=email,
            display_name=display_name,
            slack_user_id=slack_user_id,
            jumpcloud_sub=jumpcloud_sub,
        )
        return user, True

    async def link_slack_id(self, user_id: int, slack_user_id: str) -> User:
        user = await self.get_by_id(user_id)
        if user is None:
            raise ValueError(f"User {user_id} not found")
        user.slack_user_id = slack_user_id
        await self.session.flush()
        return user

    async def link_jumpcloud_sub(self, user_id: int, sub: str) -> User:
        user = await self.get_by_id(user_id)
        if user is None:
            raise ValueError(f"User {user_id} not found")
        user.jumpcloud_sub = sub
        await self.session.flush()
        return user
