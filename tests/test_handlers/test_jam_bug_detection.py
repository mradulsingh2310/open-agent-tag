"""Tests for Jam.dev bug auto-detection in the Slack handler."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from open_agent_tag.handlers.slack_helpers import (
    _JAM_LINK_RE,
    _build_jam_bug_query,
    _should_handle_jam_bug,
)


def _make_config(bug_report_channel_id: str = "C_BUGS") -> MagicMock:
    config = MagicMock()
    config.bug_report_channel_id = bug_report_channel_id
    return config


# ── _JAM_LINK_RE ────────────────────────────────────────────────────


class TestJamLinkRegex:
    def test_matches_https(self):
        assert _JAM_LINK_RE.search("https://jam.dev/s/abc-123")

    def test_matches_http(self):
        assert _JAM_LINK_RE.search("http://jam.dev/s/xyz")

    def test_matches_in_surrounding_text(self):
        text = "Check this bug: https://jam.dev/s/my-bug-id and fix it"
        m = _JAM_LINK_RE.search(text)
        assert m is not None
        assert m.group(0) == "https://jam.dev/s/my-bug-id"

    def test_no_match_other_urls(self):
        assert _JAM_LINK_RE.search("https://example.com/s/abc") is None

    def test_no_match_jam_non_s_path(self):
        assert _JAM_LINK_RE.search("https://jam.dev/other/abc") is None


# ── _should_handle_jam_bug ──────────────────────────────────────────


class TestShouldHandleJamBug:
    def test_jam_link_in_bug_channel(self):
        event = {
            "channel": "C_BUGS",
            "text": "Bug found: https://jam.dev/s/issue-42",
        }
        assert _should_handle_jam_bug(event, _make_config()) is True

    def test_no_jam_link(self):
        event = {
            "channel": "C_BUGS",
            "text": "Something is broken, see screenshot",
        }
        assert _should_handle_jam_bug(event, _make_config()) is False

    def test_wrong_channel(self):
        event = {
            "channel": "C_GENERAL",
            "text": "https://jam.dev/s/issue-42",
        }
        assert _should_handle_jam_bug(event, _make_config()) is False

    def test_no_bug_channel_configured(self):
        event = {
            "channel": "C_BUGS",
            "text": "https://jam.dev/s/issue-42",
        }
        assert _should_handle_jam_bug(event, _make_config(bug_report_channel_id="")) is False

    def test_bot_message_ignored(self):
        event = {
            "channel": "C_BUGS",
            "text": "https://jam.dev/s/issue-42",
            "bot_id": "B123",
        }
        assert _should_handle_jam_bug(event, _make_config()) is False

    def test_subtype_message_ignored(self):
        event = {
            "channel": "C_BUGS",
            "text": "https://jam.dev/s/issue-42",
            "subtype": "message_changed",
        }
        assert _should_handle_jam_bug(event, _make_config()) is False


# ── _build_jam_bug_query ────────────────────────────────────────────


class TestBuildJamBugQuery:
    def test_contains_automation_header(self):
        query = _build_jam_bug_query("https://jam.dev/s/abc", "Login is broken")
        assert query.startswith("[BUG-FIX AUTOMATION]")

    def test_contains_jam_url(self):
        url = "https://jam.dev/s/my-bug"
        query = _build_jam_bug_query(url, "some text")
        assert url in query

    def test_contains_original_text(self):
        query = _build_jam_bug_query("https://jam.dev/s/x", "Login page crashes on submit")
        assert "Login page crashes on submit" in query

    def test_requests_opus_model(self):
        query = _build_jam_bug_query("https://jam.dev/s/x", "bug")
        assert "--model opus" in query
