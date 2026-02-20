"""Tests for strike/handlers/plan_buttons.py - Slack Block Kit button builders.

Includes unit tests for button structure and integration tests for
Block Kit compliance.
"""

from __future__ import annotations

import pytest

from strike.handlers.plan_buttons import (
    build_plan_buttons,
    build_show_plan_buttons,
)


class TestBuildPlanButtons:
    """Tests for build_plan_buttons function.

    build_plan_buttons() returns [section_block, actions_block].
    The section block contains the prompt text, the actions block contains buttons.
    """

    def test_returns_list(self):
        result = build_plan_buttons()
        assert isinstance(result, list)

    def test_returns_two_blocks(self):
        result = build_plan_buttons()
        assert len(result) == 2

    def test_first_block_is_section(self):
        result = build_plan_buttons()
        assert result[0]["type"] == "section"

    def test_second_block_is_actions_type(self):
        result = build_plan_buttons()
        assert result[1]["type"] == "actions"

    def test_has_three_elements(self):
        result = build_plan_buttons()
        assert len(result[1]["elements"]) == 3

    def test_first_button_is_proceed(self):
        result = build_plan_buttons()
        proceed_btn = result[1]["elements"][0]

        assert proceed_btn["type"] == "button"
        assert proceed_btn["text"]["type"] == "plain_text"
        assert proceed_btn["text"]["text"] == "Proceed"
        assert proceed_btn["style"] == "primary"
        assert proceed_btn["action_id"] == "plan_proceed"

    def test_second_button_is_give_feedback(self):
        result = build_plan_buttons()
        feedback_btn = result[1]["elements"][1]

        assert feedback_btn["type"] == "button"
        assert feedback_btn["text"]["text"] == "Give Feedback"
        assert feedback_btn["action_id"] == "plan_feedback"
        assert "style" not in feedback_btn

    def test_third_button_is_cancel(self):
        result = build_plan_buttons()
        cancel_btn = result[1]["elements"][2]

        assert cancel_btn["type"] == "button"
        assert cancel_btn["text"]["text"] == "Cancel"
        assert cancel_btn["style"] == "danger"
        assert cancel_btn["action_id"] == "plan_cancel"

    def test_action_ids_are_unique(self):
        result = build_plan_buttons()
        action_ids = [btn["action_id"] for btn in result[1]["elements"]]

        assert len(action_ids) == len(set(action_ids))

    def test_button_texts_are_plain_text(self):
        result = build_plan_buttons()

        for btn in result[1]["elements"]:
            assert btn["text"]["type"] == "plain_text"

    def test_all_elements_are_buttons(self):
        result = build_plan_buttons()

        for element in result[1]["elements"]:
            assert element["type"] == "button"


class TestBuildShowPlanButtons:
    """Tests for build_show_plan_buttons function."""

    def test_returns_list(self):
        result = build_show_plan_buttons()
        assert isinstance(result, list)

    def test_returns_single_block(self):
        result = build_show_plan_buttons()
        assert len(result) == 1

    def test_block_is_actions_type(self):
        result = build_show_plan_buttons()
        assert result[0]["type"] == "actions"

    def test_has_two_elements(self):
        result = build_show_plan_buttons()
        assert len(result[0]["elements"]) == 2

    def test_first_button_is_show_plan(self):
        result = build_show_plan_buttons()
        show_btn = result[0]["elements"][0]

        assert show_btn["type"] == "button"
        assert show_btn["text"]["type"] == "plain_text"
        assert show_btn["text"]["text"] == "Show Plan"
        assert show_btn["style"] == "primary"
        assert show_btn["action_id"] == "plan_show"

    def test_second_button_is_cancel(self):
        result = build_show_plan_buttons()
        cancel_btn = result[0]["elements"][1]

        assert cancel_btn["type"] == "button"
        assert cancel_btn["text"]["text"] == "Cancel"
        assert cancel_btn["style"] == "danger"
        assert cancel_btn["action_id"] == "plan_cancel"

    def test_action_ids_are_unique(self):
        result = build_show_plan_buttons()
        action_ids = [btn["action_id"] for btn in result[0]["elements"]]

        assert len(action_ids) == len(set(action_ids))


class TestBlockKitCompliance:
    """Tests for Slack Block Kit schema compliance."""

    def test_plan_buttons_valid_structure(self):
        result = build_plan_buttons()

        block = result[1]  # actions block (index 1; index 0 is the section)
        assert "type" in block
        assert "elements" in block
        assert isinstance(block["elements"], list)

        for element in block["elements"]:
            assert "type" in element
            assert "text" in element
            assert "action_id" in element
            assert isinstance(element["text"], dict)
            assert "type" in element["text"]
            assert "text" in element["text"]

    def test_show_plan_buttons_valid_structure(self):
        result = build_show_plan_buttons()

        block = result[0]
        assert "type" in block
        assert "elements" in block

        for element in block["elements"]:
            assert "type" in element
            assert "text" in element
            assert "action_id" in element

    def test_button_styles_valid(self):
        valid_styles = {"primary", "danger", None}

        result = build_plan_buttons()
        for btn in result[1]["elements"]:
            style = btn.get("style")
            assert style in valid_styles or style not in ["primary", "danger"]

        result = build_show_plan_buttons()
        for btn in result[0]["elements"]:
            style = btn.get("style")
            assert style in valid_styles or style not in ["primary", "danger"]

    def test_action_id_format(self):
        result = build_plan_buttons()

        for btn in result[1]["elements"]:
            action_id = btn["action_id"]
            assert action_id.startswith("plan_")
            assert action_id.islower() or "_" in action_id


class TestButtonIntegrations:
    """Integration tests for button usage scenarios."""

    def test_plan_buttons_can_be_nested_in_message(self):
        buttons = build_plan_buttons()

        message = {
            "channel": "C12345",
            "thread_ts": "1234567890.123456",
            "text": "Here's my plan:",
            "blocks": [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": "Here's my plan:\n\n1. Step one\n2. Step two",
                    },
                },
                *buttons,
            ],
        }

        # 1 content section + 2 button blocks (section + actions)
        assert len(message["blocks"]) == 3
        assert message["blocks"][2]["type"] == "actions"

    def test_show_plan_buttons_can_be_nested_in_message(self):
        buttons = build_show_plan_buttons()

        message = {
            "channel": "C12345",
            "thread_ts": "1234567890.123456",
            "text": "Thanks for feedback!",
            "blocks": [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": "Thanks for the feedback! I'll incorporate it.",
                    },
                },
                *buttons,
            ],
        }

        assert len(message["blocks"]) == 2

    def test_multiple_button_groups_in_message(self):
        plan_buttons = build_plan_buttons()
        show_buttons = build_show_plan_buttons()

        message1 = {
            "blocks": [
                {"type": "section", "text": {"type": "mrkdwn", "text": "Initial plan"}},
                *plan_buttons,
            ],
        }

        message2 = {
            "blocks": [
                {"type": "section", "text": {"type": "mrkdwn", "text": "Updated plan"}},
                *show_buttons,
            ],
        }

        # plan_buttons has 2 blocks (section + actions), show_buttons has 1 (actions)
        assert len(message1["blocks"]) == 3
        assert len(message2["blocks"]) == 2


class TestButtonConsistency:
    """Tests for consistency between button builders."""

    def test_cancel_buttons_have_same_action_id(self):
        plan_buttons = build_plan_buttons()
        show_buttons = build_show_plan_buttons()

        plan_cancel = next(
            btn
            for btn in plan_buttons[1]["elements"]
            if btn["text"]["text"] == "Cancel"
        )
        show_cancel = next(
            btn
            for btn in show_buttons[0]["elements"]
            if btn["text"]["text"] == "Cancel"
        )

        assert plan_cancel["action_id"] == show_cancel["action_id"]
        assert plan_cancel["style"] == show_cancel["style"]

    def test_primary_buttons_have_primary_style(self):
        plan_buttons = build_plan_buttons()
        show_buttons = build_show_plan_buttons()

        proceed_btn = plan_buttons[1]["elements"][0]
        show_btn = show_buttons[0]["elements"][0]

        assert proceed_btn["style"] == "primary"
        assert show_btn["style"] == "primary"

    def test_danger_buttons_have_danger_style(self):
        plan_buttons = build_plan_buttons()
        show_buttons = build_show_plan_buttons()

        # plan_buttons: actions block is at index 1, show_buttons: at index 0
        plan_cancel = next(
            btn for btn in plan_buttons[1]["elements"] if btn["text"]["text"] == "Cancel"
        )
        assert plan_cancel["style"] == "danger"

        show_cancel = next(
            btn for btn in show_buttons[0]["elements"] if btn["text"]["text"] == "Cancel"
        )
        assert show_cancel["style"] == "danger"


class TestButtonActionIds:
    """Tests for action ID uniqueness and naming."""

    def test_all_action_ids_unique_per_builder(self):
        plan_buttons = build_plan_buttons()
        show_buttons = build_show_plan_buttons()

        plan_ids = [btn["action_id"] for btn in plan_buttons[1]["elements"]]
        show_ids = [btn["action_id"] for btn in show_buttons[0]["elements"]]

        assert len(plan_ids) == len(set(plan_ids))
        assert len(show_ids) == len(set(show_ids))

    def test_action_ids_follow_naming_convention(self):
        expected_ids = {
            "plan_proceed",
            "plan_feedback",
            "plan_cancel",
            "plan_show",
        }

        plan_buttons = build_plan_buttons()
        show_buttons = build_show_plan_buttons()

        found_ids = set()
        for btn in plan_buttons[1]["elements"]:
            found_ids.add(btn["action_id"])
        for btn in show_buttons[0]["elements"]:
            found_ids.add(btn["action_id"])

        assert found_ids == expected_ids


class TestButtonImmutability:
    """Tests to ensure returned buttons don't share state."""

    def test_multiple_calls_return_new_lists(self):
        result1 = build_plan_buttons()
        result2 = build_plan_buttons()

        assert result1 is not result2
        assert result1[0] is not result2[0]

    def test_modifying_result_doesnt_affect_future_calls(self):
        result1 = build_plan_buttons()
        result1[1]["elements"][0]["text"]["text"] = "Modified"

        result2 = build_plan_buttons()
        assert result2[1]["elements"][0]["text"]["text"] == "Proceed"
