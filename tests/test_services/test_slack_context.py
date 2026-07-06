"""Tests for Slack context tools — permalink parsing, config loading, formatting."""

from __future__ import annotations

import textwrap
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.services.slack.config import (
    SlackChannelConfig,
    SlackContextSettings,
    load_slack_config,
)
from open_agent_tag.services.slack.links import PERMALINK_RE, parse_permalink
from open_agent_tag.services.slack.search import _extract_image_indicators, _format_ts

# ── Permalink parsing ────────────────────────────────────────────────


class TestParsePermalink:
    def test_standard_permalink(self):
        url = "https://acme.slack.com/archives/C01234ABCDE/p1706123456789012"
        channel, msg_ts, thread_ts = parse_permalink(url)
        assert channel == "C01234ABCDE"
        assert msg_ts == "1706123456.789012"
        assert thread_ts is None

    def test_permalink_with_thread_ts(self):
        url = (
            "https://acme.slack.com/archives/C05678FGHIJ/p1706123456789012"
            "?thread_ts=1706000000.000000&cid=C05678FGHIJ"
        )
        channel, msg_ts, thread_ts = parse_permalink(url)
        assert channel == "C05678FGHIJ"
        assert msg_ts == "1706123456.789012"
        assert thread_ts == "1706000000.000000"

    def test_invalid_url_raises(self):
        with pytest.raises(ValueError, match="Not a valid Slack permalink"):
            parse_permalink("https://example.com/not-a-slack-link")

    def test_regex_matches_various_workspaces(self):
        urls = [
            "https://my-company.slack.com/archives/C123456/p1234567890123456",
            "https://a.slack.com/archives/C999999999/p0000000000000001",
        ]
        for url in urls:
            assert PERMALINK_RE.search(url) is not None


# ── Config loading ───────────────────────────────────────────────────


class TestLoadSlackConfig:
    def test_load_valid_config(self, tmp_path: Path):
        yaml_content = textwrap.dedent("""\
            channels:
              - id: C01234ABCDE
                name: "#engineering"
                description: "Engineering discussion"
                keywords: [deploy, incident]
              - id: C05678FGHIJ
                name: "#product"
                description: "Product discussions"
            settings:
              max_search_results: 15
              max_thread_messages: 30
        """)
        config_file = tmp_path / "slack.yaml"
        config_file.write_text(yaml_content)

        channels, settings = load_slack_config(config_file)

        assert len(channels) == 2
        assert channels[0].id == "C01234ABCDE"
        assert channels[0].name == "#engineering"
        assert channels[0].keywords == ["deploy", "incident"]
        assert channels[1].keywords == []
        assert settings.max_search_results == 15
        assert settings.max_thread_messages == 30
        assert settings.thread_summary_model == "claude-haiku-4-5-20251001"

    def test_load_missing_file_returns_defaults(self, tmp_path: Path):
        channels, settings = load_slack_config(tmp_path / "nonexistent.yaml")
        assert channels == []
        assert settings.max_search_results == 20

    def test_load_empty_yaml(self, tmp_path: Path):
        config_file = tmp_path / "slack.yaml"
        config_file.write_text("")
        channels, settings = load_slack_config(config_file)
        assert channels == []
        assert isinstance(settings, SlackContextSettings)

    def test_channels_without_id_skipped(self, tmp_path: Path):
        yaml_content = textwrap.dedent("""\
            channels:
              - name: "#no-id"
                description: "Missing ID"
              - id: C111
                name: "#has-id"
        """)
        config_file = tmp_path / "slack.yaml"
        config_file.write_text(yaml_content)

        channels, _ = load_slack_config(config_file)
        assert len(channels) == 1
        assert channels[0].id == "C111"


# ── Formatting helpers ───────────────────────────────────────────────


class TestFormatHelpers:
    def test_format_ts_valid(self):
        result = _format_ts("1706123456.789012")
        assert "2024" in result  # Should be a 2024 date

    def test_format_ts_invalid(self):
        assert _format_ts("not-a-timestamp") == "not-a-timestamp"

    def test_extract_image_indicators_with_images(self):
        files = [
            {"mimetype": "image/png", "name": "screenshot.png", "id": "F123"},
            {"mimetype": "application/pdf", "name": "doc.pdf", "id": "F456"},
            {"mimetype": "image/jpeg", "name": "photo.jpg", "id": "F789"},
        ]
        result = _extract_image_indicators(files)
        assert "[Image: screenshot.png (file_id: F123)]" in result
        assert "[Image: photo.jpg (file_id: F789)]" in result
        assert "doc.pdf" not in result

    def test_extract_image_indicators_no_images(self):
        files = [{"mimetype": "text/plain", "name": "readme.txt", "id": "F111"}]
        assert _extract_image_indicators(files) == ""


# ── Search result formatting ─────────────────────────────────────────


class TestSearchFormatting:
    @pytest.mark.asyncio
    async def test_search_messages_empty_result(self):
        """search_messages returns clear message when no results."""
        from open_agent_tag.services.slack import SlackContextClient

        mock_user_client = AsyncMock()
        mock_user_client.search_messages = AsyncMock(
            return_value={"messages": {"matches": [], "total": 0}}
        )

        client = object.__new__(SlackContextClient)
        client._user_client = mock_user_client
        client._bot_client = AsyncMock()
        client._settings = SlackContextSettings()
        client._user_cache = {}

        result = await client.search_messages("nonexistent query")
        assert "No messages found" in result

    @pytest.mark.asyncio
    async def test_search_messages_formats_results(self):
        """search_messages formats results with channel, user, and permalink."""
        from open_agent_tag.services.slack import SlackContextClient

        mock_user_client = AsyncMock()
        mock_user_client.search_messages = AsyncMock(
            return_value={
                "messages": {
                    "matches": [
                        {
                            "text": "deploy completed successfully",
                            "channel": {"name": "engineering"},
                            "user": "U111",
                            "permalink": "https://acme.slack.com/archives/C123/p1234567890123456",
                            "ts": "1706123456.789",
                            "files": [],
                        }
                    ],
                    "total": 1,
                }
            }
        )

        mock_bot_client = AsyncMock()
        mock_bot_client.users_info = AsyncMock(
            return_value={"user": {"profile": {"display_name": "Alice"}}}
        )

        client = object.__new__(SlackContextClient)
        client._user_client = mock_user_client
        client._bot_client = mock_bot_client
        client._settings = SlackContextSettings()
        client._user_cache = {}

        result = await client.search_messages("deploy")
        assert "deploy completed successfully" in result
        assert "#engineering" in result
        assert "Alice" in result

    @pytest.mark.asyncio
    async def test_search_messages_resolves_legacy_mention_format(self):
        """User mentions in legacy <@UID|name> format are resolved to display names."""
        from open_agent_tag.services.slack import SlackContextClient

        mock_user_client = AsyncMock()
        mock_user_client.search_messages = AsyncMock(
            return_value={
                "messages": {
                    "matches": [
                        {
                            # Legacy format with |username
                            "text": "Hey <@U0852P1G4AC|praneet> check this out",
                            "channel": {"name": "general"},
                            "user": "U0852P1G4AC",
                            "permalink": "https://acme.slack.com/archives/C123/p1234567890123456",
                            "ts": "1706123456.789",
                            "files": [],
                        }
                    ],
                    "total": 1,
                }
            }
        )

        mock_bot_client = AsyncMock()
        mock_bot_client.users_info = AsyncMock(
            return_value={"user": {"profile": {"display_name": "Praneet Tiwari"}}}
        )

        client = object.__new__(SlackContextClient)
        client._user_client = mock_user_client
        client._bot_client = mock_bot_client
        client._settings = SlackContextSettings()
        client._user_cache = {}

        result = await client.search_messages("check this out")
        # The legacy <@U0852P1G4AC|praneet> should be resolved to @Praneet Tiwari
        assert "@Praneet Tiwari" in result
        # The raw legacy format should NOT appear in the output
        assert "<@U0852P1G4AC|praneet>" not in result
        assert "<@U0852P1G4AC>" not in result


# ── Thread reading ───────────────────────────────────────────────────


class TestThreadReading:
    @pytest.mark.asyncio
    async def test_read_thread_short_returns_verbatim(self):
        """Threads with <=10 messages are returned verbatim."""
        from open_agent_tag.services.slack import SlackContextClient

        messages = [
            {"user": "U111", "ts": "1706000000.000", "text": f"Message {i}", "files": []}
            for i in range(5)
        ]
        mock_bot = AsyncMock()
        mock_bot.conversations_replies = AsyncMock(return_value={"messages": messages})
        mock_bot.users_info = AsyncMock(return_value={"user": {"profile": {"display_name": "Bob"}}})

        client = object.__new__(SlackContextClient)
        client._bot_client = mock_bot
        client._user_client = AsyncMock()
        client._settings = SlackContextSettings()
        client._user_cache = {}

        result = await client.read_thread("C123", "1706000000.000")
        assert "5 messages" in result
        assert "Message 0" in result
        assert "Message 4" in result

    @pytest.mark.asyncio
    async def test_read_thread_channel_not_found(self):
        """Returns clear error when bot can't access channel."""
        from slack_sdk.errors import SlackApiError

        from open_agent_tag.services.slack import SlackContextClient

        mock_bot = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.__getitem__ = lambda self, key: "channel_not_found"
        mock_resp.status_code = 200
        mock_bot.conversations_replies = AsyncMock(
            side_effect=SlackApiError("channel_not_found", mock_resp)
        )

        client = object.__new__(SlackContextClient)
        client._bot_client = mock_bot
        client._settings = SlackContextSettings()
        client._user_cache = {}

        result = await client.read_thread("C999", "123.456")
        assert "not found" in result
        assert "not be invited" in result


# ── Link resolution ──────────────────────────────────────────────────


class TestLinkResolution:
    @pytest.mark.asyncio
    async def test_resolve_link_with_replies(self):
        """resolve_link shows reply count and suggests read_slack_thread."""
        from open_agent_tag.services.slack import SlackContextClient

        mock_bot = AsyncMock()
        mock_bot.conversations_replies = AsyncMock(
            return_value={
                "messages": [
                    {
                        "user": "U111",
                        "text": "Starting deploy now",
                        "ts": "1706000000.000",
                        "reply_count": 5,
                    }
                ]
            }
        )
        mock_bot.users_info = AsyncMock(
            return_value={"user": {"profile": {"display_name": "Charlie"}}}
        )

        client = object.__new__(SlackContextClient)
        client._bot_client = mock_bot
        client._user_client = AsyncMock()
        client._settings = SlackContextSettings()
        client._user_cache = {}

        result = await client.resolve_link(
            "https://acme.slack.com/archives/C01234ABCDE/p1706000000000000"
        )
        assert "Charlie" in result
        assert "Starting deploy now" in result
        assert "5 replies" in result
        assert "read_slack_thread" in result

    @pytest.mark.asyncio
    async def test_resolve_link_invalid_url(self):
        from open_agent_tag.services.slack import SlackContextClient

        client = object.__new__(SlackContextClient)
        client._bot_client = AsyncMock()
        client._settings = SlackContextSettings()
        client._user_cache = {}

        result = await client.resolve_link("https://example.com/not-slack")
        assert "Not a valid Slack permalink" in result


# ── list_channels ────────────────────────────────────────────────────


class TestListChannels:
    def test_list_channels_with_channels(self):
        from open_agent_tag.services.slack import SlackContextClient

        client = object.__new__(SlackContextClient)
        client._channels = [
            SlackChannelConfig(
                id="C123",
                name="#engineering",
                description="Engineering talk",
                keywords=["deploy", "incident"],
            )
        ]

        result = client.list_channels()
        assert "#engineering" in result
        assert "C123" in result
        assert "deploy, incident" in result

    def test_list_channels_empty(self):
        from open_agent_tag.services.slack import SlackContextClient

        client = object.__new__(SlackContextClient)
        client._channels = []

        result = client.list_channels()
        assert "No Slack channels configured" in result


# ── Dispatcher routing ───────────────────────────────────────────────


class TestDispatcherSlackTools:
    @pytest.mark.asyncio
    async def test_slack_tools_unavailable_without_client(self):
        """All Slack tools return unavailable message when client is None."""
        from open_agent_tag.tools.dispatcher import ToolDispatcher

        dispatcher = ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            slack_context_client=None,
        )

        result = await dispatcher._handle_search_slack({"query": "test"})
        assert "SLACK_USER_TOKEN not configured" in result

        result = await dispatcher._handle_list_slack_channels({})
        assert "SLACK_USER_TOKEN not configured" in result

        result = await dispatcher._handle_fetch_slack_image({"file_id": "F123"})
        assert isinstance(result, list)
        assert "SLACK_USER_TOKEN not configured" in result[0]["text"]
