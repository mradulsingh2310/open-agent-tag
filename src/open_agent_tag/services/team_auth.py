"""Team authorization service - checks Slack usergroup membership for coding features."""

from __future__ import annotations

import logging
from typing import Any

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

log = logging.getLogger("open_agent_tag.team_auth")

CODING_TOOLS_BLOCKED_FOR_NON_ENGINEERS = {
    "Write",
    "Edit",
    "Bash",
    "mcp__open_agent_tag__create_worktree",
    "mcp__open_agent_tag__git_commit",
    "mcp__open_agent_tag__git_create_pr",
    "mcp__open_agent_tag__git_merge",
}


class TeamAuth:
    """Service to check if a user is a member of the allowed coding usergroup."""

    def __init__(
        self,
        client: AsyncWebClient,
        usergroup_name: str = "dept-engineering",
    ) -> None:
        self._client = client
        self._usergroup_name = usergroup_name
        self._usergroup_id: str | None = None
        self._member_ids: set[str] = set()
        self._initialized = False

    async def initialize(self) -> bool:
        """Discover the usergroup and fetch member list. Returns True if successful."""
        try:
            self._usergroup_id = await self._discover_usergroup()
            if not self._usergroup_id:
                log.warning(
                    "Could not find usergroup '%s' - coding features will be available to all",
                    self._usergroup_name,
                )
                self._initialized = True
                return True

            await self._refresh_member_list()
            self._initialized = True
            log.info(
                "TeamAuth initialized: %d members in @%s (%s)",
                len(self._member_ids),
                self._usergroup_name,
                self._usergroup_id,
            )
            return True
        except Exception as e:
            log.error("Failed to initialize TeamAuth: %s", e)
            self._initialized = True
            return False

    async def _discover_usergroup(self) -> str | None:
        """Find the usergroup ID by name."""
        try:
            response = await self._client.usergroups_list(include_users=False)
            usergroups: list[dict[str, Any]] = response.get("usergroups", [])

            for ug in usergroups:
                handle = ug.get("handle", "")
                name = ug.get("name", "")
                if handle == self._usergroup_name or name == self._usergroup_name:
                    ug_id = ug.get("id")
                    log.info("Found usergroup '%s' with ID: %s", self._usergroup_name, ug_id)
                    return ug_id

            log.warning("Usergroup '%s' not found in Slack", self._usergroup_name)
            return None

        except SlackApiError as e:
            log.error("Failed to list usergroups: %s", e)
            return None

    async def _refresh_member_list(self) -> None:
        """Fetch the current list of users in the usergroup."""
        if not self._usergroup_id:
            return

        try:
            response = await self._client.usergroups_users_list(
                usergroup=self._usergroup_id,
                include_disabled=False,
            )
            users: list[str] = response.get("users", [])
            self._member_ids = set(users)
            log.debug("Refreshed member list: %d users", len(self._member_ids))
        except SlackApiError as e:
            log.error("Failed to get usergroup users: %s", e)

    async def refresh(self) -> None:
        """Manually refresh the member list (can be called periodically)."""
        if self._usergroup_id:
            await self._refresh_member_list()

    def is_member(self, user_id: str) -> bool:
        """Check if a user is a member of the allowed usergroup."""
        if not self._initialized:
            log.warning("TeamAuth not initialized - allowing access")
            return True
        if not self._usergroup_id:
            log.warning("No usergroup configured - allowing all access")
            return True
        return user_id in self._member_ids

    @property
    def is_configured(self) -> bool:
        """Return True if a usergroup ID was found and configured."""
        return self._usergroup_id is not None

    @property
    def member_count(self) -> int:
        """Return the number of members in the usergroup."""
        return len(self._member_ids)
