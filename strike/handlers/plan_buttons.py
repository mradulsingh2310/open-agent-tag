"""Slack Block Kit button layouts for plan-mode approval flow."""

from __future__ import annotations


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
