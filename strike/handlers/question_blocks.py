"""Slack Block Kit builders for interactive agent questions.

Builds rich UI blocks for the ask_user_question MCP tool and converts
interactive responses into static "answered" blocks for thread cleanup.
"""

from __future__ import annotations

from typing import Any


def build_question_blocks(
    questions: list[dict[str, Any]],
    thread_ts: str,
) -> list[dict[str, Any]]:
    """Build Block Kit blocks for a list of questions.

    Each question produces:
    - A header section with the question text
    - Radio buttons (single-select) or checkboxes (multi-select)
    - A plain_text_input for "Other" free-text answers

    A caution block and Submit / Skip buttons are appended at the end.
    """
    blocks: list[dict[str, Any]] = []

    for idx, q in enumerate(questions):
        header = q.get("header", "")
        question_text = q.get("question", "")
        options = q.get("options", [])
        multi = q.get("multiSelect", False)

        # Section: header chip + question
        display_text = f"*{header}*\n{question_text}" if header else question_text
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": display_text},
        })

        # Build option objects — append "Other" at the end
        block_options = []
        for opt in options:
            label = opt.get("label", "")
            desc = opt.get("description", "")
            option_obj: dict[str, Any] = {
                "text": {"type": "plain_text", "text": label[:75]},
                "value": label,
            }
            if desc:
                option_obj["description"] = {
                    "type": "plain_text",
                    "text": desc[:75],
                }
            block_options.append(option_obj)

        block_options.append({
            "text": {"type": "plain_text", "text": "Other"},
            "value": "__other__",
        })

        # Radio buttons or checkboxes
        element_type = "checkboxes" if multi else "radio_buttons"
        action_id = f"question_select_{idx}"

        blocks.append({
            "type": "actions",
            "block_id": f"question_block_{idx}",
            "elements": [
                {
                    "type": element_type,
                    "action_id": action_id,
                    "options": block_options,
                }
            ],
        })

        # Plain-text input for "Other" free-text
        blocks.append({
            "type": "input",
            "block_id": f"question_other_block_{idx}",
            "optional": True,
            "element": {
                "type": "plain_text_input",
                "action_id": f"question_other_input_{idx}",
                "placeholder": {
                    "type": "plain_text",
                    "text": "Type your own answer here...",
                },
            },
            "label": {
                "type": "plain_text",
                "text": "Custom answer (optional)",
            },
        })

    # Caution block
    blocks.append({
        "type": "context",
        "elements": [
            {
                "type": "mrkdwn",
                "text": ":warning: These questions need to be answered within 5 minutes or your session will continue without answers.",
            }
        ],
    })

    # Submit + Skip buttons
    blocks.append({
        "type": "actions",
        "block_id": "question_actions",
        "elements": [
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "Submit"},
                "style": "primary",
                "action_id": "question_submit",
                "value": thread_ts,
            },
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "Skip"},
                "action_id": "question_skip",
                "value": thread_ts,
            },
        ],
    })

    return blocks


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
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": ":fast_forward: *Questions skipped*"},
        })
        return blocks

    for idx, q in enumerate(questions):
        header = q.get("header", "")
        question_text = q.get("question", "")
        display_text = f"*{header}*\n{question_text}" if header else question_text

        answer_key = str(idx)
        answer = answers.get(answer_key, "_No answer_")
        if isinstance(answer, list):
            answer = ", ".join(answer)

        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"{display_text}\n:white_check_mark: {answer}",
            },
        })

    blocks.append({
        "type": "context",
        "elements": [
            {"type": "mrkdwn", "text": ":white_check_mark: Answers submitted"},
        ],
    })

    return blocks
