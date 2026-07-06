"""Tests for plan_buttons.py — post-click block builders and feedback modal."""

from __future__ import annotations

import json

from open_agent_tag.handlers.plan_buttons import (
    build_cancelled_blocks,
    build_feedback_modal,
    build_feedback_selected_blocks,
    build_feedback_submitted_blocks,
    build_plan_buttons,
    build_proceed_selected_blocks,
)


class TestBuildPlanButtons:
    """Existing build_plan_buttons still works."""

    def test_has_actions_block(self):
        blocks = build_plan_buttons()
        action_blocks = [b for b in blocks if b["type"] == "actions"]
        assert len(action_blocks) == 1

    def test_has_three_buttons(self):
        blocks = build_plan_buttons()
        actions = [b for b in blocks if b["type"] == "actions"][0]
        assert len(actions["elements"]) == 3


class TestProceedSelectedBlocks:
    def test_returns_section(self):
        blocks = build_proceed_selected_blocks()
        assert len(blocks) == 1
        assert blocks[0]["type"] == "section"

    def test_contains_checkmark(self):
        blocks = build_proceed_selected_blocks()
        text = blocks[0]["text"]["text"]
        assert ":white_check_mark:" in text
        assert "Proceed" in text


class TestCancelledBlocks:
    def test_returns_section(self):
        blocks = build_cancelled_blocks()
        assert len(blocks) == 1
        assert blocks[0]["type"] == "section"

    def test_contains_x(self):
        blocks = build_cancelled_blocks()
        text = blocks[0]["text"]["text"]
        assert ":x:" in text
        assert "Cancelled" in text


class TestFeedbackSelectedBlocks:
    def test_returns_section(self):
        blocks = build_feedback_selected_blocks()
        assert len(blocks) == 1

    def test_contains_speech_balloon(self):
        text = build_feedback_selected_blocks()[0]["text"]["text"]
        assert ":speech_balloon:" in text
        assert "Give Feedback" in text


class TestFeedbackSubmittedBlocks:
    def test_shows_feedback_text(self):
        blocks = build_feedback_submitted_blocks("Please add error handling")
        text = blocks[0]["text"]["text"]
        assert "Please add error handling" in text

    def test_truncates_long_text(self):
        long_text = "x" * 500
        blocks = build_feedback_submitted_blocks(long_text)
        text = blocks[0]["text"]["text"]
        assert text.endswith("...")
        assert len(text) < 500

    def test_short_text_not_truncated(self):
        blocks = build_feedback_submitted_blocks("short")
        text = blocks[0]["text"]["text"]
        assert "..." not in text


class TestBuildFeedbackModal:
    def test_modal_type(self):
        modal = build_feedback_modal("ts123", "btn456")
        assert modal["type"] == "modal"

    def test_callback_id(self):
        modal = build_feedback_modal("ts123", "btn456")
        assert modal["callback_id"] == "plan_feedback_modal"

    def test_private_metadata_contains_timestamps(self):
        modal = build_feedback_modal("ts123", "btn456")
        meta = json.loads(modal["private_metadata"])
        assert meta["thread_ts"] == "ts123"
        assert meta["button_message_ts"] == "btn456"

    def test_has_input_block(self):
        modal = build_feedback_modal("ts123", "btn456")
        blocks = modal["blocks"]
        assert len(blocks) == 1
        assert blocks[0]["type"] == "input"

    def test_input_is_multiline(self):
        modal = build_feedback_modal("ts123", "btn456")
        element = modal["blocks"][0]["element"]
        assert element["type"] == "plain_text_input"
        assert element["multiline"] is True

    def test_submit_button_text(self):
        modal = build_feedback_modal("ts123", "btn456")
        assert modal["submit"]["text"] == "Send Feedback"
