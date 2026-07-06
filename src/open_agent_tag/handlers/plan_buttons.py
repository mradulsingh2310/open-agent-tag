"""Slack Block Kit button layouts for plan-mode approval flow."""

from __future__ import annotations

import json


def build_plan_buttons() -> list[dict]:
    """Build Slack Block Kit action buttons for plan approval.

    Shown after the agent presents its plan: Proceed / Give Feedback / Cancel.
    """
    return [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": "Do you want to implement this plan?"},
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Proceed"},
                    "style": "primary",
                    "action_id": "plan_proceed",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Give Feedback"},
                    "action_id": "plan_feedback",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Cancel"},
                    "style": "danger",
                    "action_id": "plan_cancel",
                },
            ],
        },
    ]


def build_show_plan_buttons() -> list[dict]:
    """Build buttons shown after user provides feedback: Show Plan / Cancel."""
    return [
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Show Plan"},
                    "style": "primary",
                    "action_id": "plan_show",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Cancel"},
                    "style": "danger",
                    "action_id": "plan_cancel",
                },
            ],
        }
    ]


# ── Post-click state blocks ──────────────────────────────────────────


def build_proceed_selected_blocks() -> list[dict]:
    """Blocks shown after user clicks Proceed."""
    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": ":white_check_mark: *Proceed* selected — starting implementation...",
            },
        }
    ]


def build_cancelled_blocks() -> list[dict]:
    """Blocks shown after user clicks Cancel."""
    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": ":x: *Cancelled* — plan discarded",
            },
        }
    ]


def build_feedback_selected_blocks() -> list[dict]:
    """Blocks shown after user clicks Give Feedback (before modal)."""
    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": ":speech_balloon: *Give Feedback* selected — opening feedback form...",
            },
        }
    ]


def build_feedback_submitted_blocks(text: str) -> list[dict]:
    """Blocks shown after user submits feedback via modal."""
    truncated = text[:300] + "..." if len(text) > 300 else text
    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f":speech_balloon: *Feedback:* {truncated}",
            },
        }
    ]


# ── Feedback modal ────────────────────────────────────────────────────


def build_feedback_modal(thread_ts: str, button_message_ts: str) -> dict:
    """Build a Slack modal view for collecting plan feedback."""
    return {
        "type": "modal",
        "callback_id": "plan_feedback_modal",
        "private_metadata": json.dumps(
            {"thread_ts": thread_ts, "button_message_ts": button_message_ts}
        ),
        "title": {"type": "plain_text", "text": "Plan Feedback"},
        "submit": {"type": "plain_text", "text": "Send Feedback"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "input",
                "block_id": "feedback_block",
                "element": {
                    "type": "plain_text_input",
                    "action_id": "feedback_input",
                    "multiline": True,
                    "placeholder": {
                        "type": "plain_text",
                        "text": "What changes would you like to the plan?",
                    },
                },
                "label": {"type": "plain_text", "text": "Your Feedback"},
            }
        ],
    }
