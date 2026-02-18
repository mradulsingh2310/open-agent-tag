"""Slack context base client — dual-token auth for search + conversations."""

from __future__ import annotations

import logging

import aiohttp
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.errors import SlackApiError

from strike.common.retry import RateLimitError, retry
from strike.services.slack.config import SlackChannelConfig, SlackContextSettings

log = logging.getLogger("strike.slack_context")


class SlackContextClientBase:
    """Base Slack context client with dual-token auth.

    - user_client (xoxp-): required for search.messages API
    - bot_client (xoxb-): used for conversations.replies, files.info
    """

    def __init__(
        self,
        *,
        bot_token: str,
        user_token: str,
        anthropic_api_key: str,
        channels: list[SlackChannelConfig],
        settings: SlackContextSettings,
    ) -> None:
        self._user_client = AsyncWebClient(token=user_token)
        self._bot_client = AsyncWebClient(token=bot_token)
        self._anthropic_api_key = anthropic_api_key
        self._channels = channels
        self._settings = settings
        self._aio_session: aiohttp.ClientSession | None = None
        self._bot_token = bot_token
        self._user_cache: dict[str, str] = {}

    async def _get_aio_session(self) -> aiohttp.ClientSession:
        if self._aio_session is None or self._aio_session.closed:
            self._aio_session = aiohttp.ClientSession()
        return self._aio_session

    async def close(self) -> None:
        if self._aio_session and not self._aio_session.closed:
            await self._aio_session.close()

    @retry()
    async def verify(self) -> bool:
        """Verify user token credentials via auth.test."""
        try:
            resp = await self._user_client.auth_test()
            user = resp.get("user", "unknown")
            log.info("Slack context auth OK — connected as %s", user)
            return True
        except SlackApiError as e:
            if e.response.status_code == 429:
                retry_after = float(e.response.headers.get("Retry-After", 5))
                raise RateLimitError("Slack 429", retry_after=retry_after)
            log.error("Slack context auth FAILED: %s", e.response["error"])
            return False

    def list_channels(self) -> str:
        """Return the pre-configured channel registry as formatted text."""
        if not self._channels:
            return "No Slack channels configured. Add channels to config/slack.yaml."
        lines = []
        for ch in self._channels:
            kw = ", ".join(ch.keywords) if ch.keywords else "none"
            lines.append(
                f"• **{ch.name}** (id: {ch.id})\n"
                f"  {ch.description}\n"
                f"  Keywords: {kw}"
            )
        return "\n\n".join(lines)

    @retry()
    async def _resolve_user(self, user_id: str) -> str:
        """Resolve a Slack user ID to display name (cached)."""
        if user_id in self._user_cache:
            return self._user_cache[user_id]
        try:
            resp = await self._bot_client.users_info(user=user_id)
            profile = resp["user"].get("profile", {})
            name = (
                profile.get("display_name")
                or profile.get("real_name")
                or resp["user"].get("name", user_id)
            )
            self._user_cache[user_id] = name
            return name
        except SlackApiError:
            self._user_cache[user_id] = user_id
            return user_id
