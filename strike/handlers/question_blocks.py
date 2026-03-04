"""Slack Block Kit builders for interactive agent questions.

Builds a compact preview message for the thread and a modal form
for the ask_user_question MCP tool.  Converts interactive responses
into static "answered" blocks for thread cleanup.
"""

from __future__ import annotations

import json
from typing import Any


def build_question_preview_blocks(
    questions: list[dict[str, Any]],
    thread_ts: str,
) -> list[dict[str, Any]]:
    """Build a compact thread message with an 'Answer Questions' button.

    The message shows a summary of questions; clicking the button opens the
    full modal form.
    """
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": "Questions for You"},
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Strike needs your input on {len(questions)} question(s)",
                }
            ],
        },
    ]

    for q in questions:
        header = q.get("header", "")
        question_text = q.get("question", "")
        display = f"*{header}*: {question_text}" if header else question_text
        blocks.append(
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": display},
            }
        )

    blocks.append({"type": "divider"})

    blocks.append(
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Answer Questions"},
                    "action_id": "question_open_modal",
                    "value": thread_ts,
                    "style": "primary",
                }
            ],
        }
    )

    return blocks


def build_question_modal(
    questions: list[dict[str, Any]],
    private_metadata: dict[str, str],
) -> dict[str, Any]:
    """Build a Slack modal view dict containing the full question form.

    ``private_metadata`` must include ``thread_ts``, ``channel``, and
    ``message_ts`` so the submission handler can update the thread message.
    """
    modal_blocks: list[dict[str, Any]] = []

    for idx, q in enumerate(questions):
        header = q.get("header", "")
        question_text = q.get("question", "")
        options = q.get("options", [])
        multi = q.get("multiSelect", False)

        if header:
            modal_blocks.append(
                {
                    "type": "header",
                    "text": {"type": "plain_text", "text": header[:150]},
                }
            )

        modal_blocks.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": question_text}],
            }
        )

        # Build option objects with mrkdwn text
        block_options = []
        for opt in options:
            label = opt.get("label", "")
            desc = opt.get("description", "")
            option_obj: dict[str, Any] = {
                "text": {"type": "mrkdwn", "text": f"*{label[:72]}*"},
                "value": label,
            }
            if desc:
                option_obj["description"] = {
                    "type": "mrkdwn",
                    "text": desc[:150],
                }
            block_options.append(option_obj)

        block_options.append(
            {
                "text": {"type": "mrkdwn", "text": "Other"},
                "value": "__other__",
            }
        )

        element_type = "checkboxes" if multi else "radio_buttons"

        modal_blocks.append(
            {
                "type": "input",
                "block_id": f"question_block_{idx}",
                "optional": True,
                "element": {
                    "type": element_type,
                    "action_id": f"question_select_{idx}",
                    "options": block_options,
                },
                "label": {"type": "plain_text", "text": "Select an option"},
            }
        )

        # Free-text custom answer
        modal_blocks.append(
            {
                "type": "input",
                "block_id": f"question_other_block_{idx}",
                "optional": True,
                "element": {
                    "type": "plain_text_input",
                    "action_id": f"question_other_input_{idx}",
                    "multiline": True,
                    "placeholder": {
                        "type": "plain_text",
                        "text": "Type your own answer here...",
                    },
                },
                "label": {"type": "plain_text", "text": "Custom answer (optional)"},
            }
        )

        modal_blocks.append({"type": "divider"})

    return {
        "type": "modal",
        "callback_id": "question_submit_modal",
        "notify_on_close": True,
        "private_metadata": json.dumps(private_metadata),
        "title": {"type": "plain_text", "text": "Answer Questions"},
        "submit": {"type": "plain_text", "text": "Submit Answers"},
        "close": {"type": "plain_text", "text": "Skip"},
        "blocks": modal_blocks,
    }


def build_answered_blocks(
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    skipped: bool = False,
) -> list[dict[str, Any]]:
    """Build static blocks showing questions and their selected answers.

    Replaces the interactive message after submission so the thread stays clean.
    """
    blocks: list[dict[str, Any]] = []

    if skipped:
        blocks.append(
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": ":fast_forward: *Questions skipped*"},
            }
        )
        return blocks

    for idx, q in enumerate(questions):
        header = q.get("header", "")
        question_text = q.get("question", "")
        display_text = f"*{header}*\n{question_text}" if header else question_text

        answer = answers.get(str(idx))
        if answer is None:
            answer = "_No answer_"
            emoji = ":heavy_minus_sign:"
        else:
            emoji = ":white_check_mark:"
        if isinstance(answer, list):
            answer = ", ".join(answer)

        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"{display_text}\n{emoji} {answer}",
                },
            }
        )

    blocks.append(
        {
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": ":white_check_mark: Answers submitted"},
            ],
        }
    )

    return blocks
