"""Tests for src/open_agent_tag/handlers/question_blocks.py — Block Kit builders."""

from __future__ import annotations

import json

import pytest

from open_agent_tag.handlers.question_blocks import (
    build_answered_blocks,
    build_question_modal,
    build_question_preview_blocks,
)

# ── Fixtures ──────────────────────────────────────────────────────────

SINGLE_QUESTION = [
    {
        "question": "Which database should we use?",
        "header": "Database",
        "options": [
            {"label": "PostgreSQL", "description": "Relational, mature"},
            {"label": "MongoDB", "description": "Document store, flexible schema"},
        ],
        "multiSelect": False,
    }
]

MULTI_QUESTION = [
    {
        "question": "Which features do you want?",
        "header": "Features",
        "options": [
            {"label": "Auth", "description": "User authentication"},
            {"label": "Logging", "description": "Structured logging"},
            {"label": "Caching", "description": "Redis caching layer"},
        ],
        "multiSelect": True,
    }
]

TWO_QUESTIONS = SINGLE_QUESTION + MULTI_QUESTION

PRIVATE_META = {"thread_ts": "123.456", "channel": "C123", "message_ts": "789.012"}


# ── build_question_preview_blocks ────────────────────────────────────


class TestBuildQuestionPreviewBlocks:
    def test_returns_list(self):
        result = build_question_preview_blocks(SINGLE_QUESTION, "123.456")
        assert isinstance(result, list)

    def test_has_header(self):
        result = build_question_preview_blocks(SINGLE_QUESTION, "123.456")
        assert result[0]["type"] == "header"
        assert result[0]["text"]["text"] == "Questions for You"

    def test_context_shows_question_count(self):
        result = build_question_preview_blocks(TWO_QUESTIONS, "123.456")
        ctx = result[1]
        assert ctx["type"] == "context"
        assert "2 question(s)" in ctx["elements"][0]["text"]

    def test_question_previews_shown(self):
        result = build_question_preview_blocks(TWO_QUESTIONS, "123.456")
        # After header + context, there should be 2 section blocks (one per question)
        sections = [b for b in result if b["type"] == "section"]
        assert len(sections) == 2
        assert "*Database*" in sections[0]["text"]["text"]
        assert "*Features*" in sections[1]["text"]["text"]

    def test_has_divider(self):
        result = build_question_preview_blocks(SINGLE_QUESTION, "123.456")
        dividers = [b for b in result if b["type"] == "divider"]
        assert len(dividers) == 1

    def test_answer_button_present(self):
        result = build_question_preview_blocks(SINGLE_QUESTION, "123.456")
        actions = [b for b in result if b["type"] == "actions"]
        assert len(actions) == 1
        button = actions[0]["elements"][0]
        assert button["action_id"] == "question_open_modal"
        assert button["value"] == "123.456"
        assert button["style"] == "primary"


# ── build_question_modal ─────────────────────────────────────────────


class TestBuildQuestionModal:
    def test_returns_modal_type(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        assert modal["type"] == "modal"

    def test_callback_id(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        assert modal["callback_id"] == "question_submit_modal"

    def test_private_metadata_passthrough(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        meta = json.loads(modal["private_metadata"])
        assert meta["thread_ts"] == "123.456"
        assert meta["channel"] == "C123"
        assert meta["message_ts"] == "789.012"

    def test_submit_and_close_labels(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        assert modal["submit"]["text"] == "Submit Answers"
        assert modal["close"]["text"] == "Skip"

    def test_radio_buttons_for_single_select(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        input_blocks = [
            b
            for b in modal["blocks"]
            if b["type"] == "input" and b.get("block_id", "").startswith("question_block_")
        ]
        assert len(input_blocks) == 1
        element = input_blocks[0]["element"]
        assert element["type"] == "radio_buttons"
        assert element["action_id"] == "question_select_0"

    def test_checkboxes_for_multi_select(self):
        modal = build_question_modal(MULTI_QUESTION, PRIVATE_META)
        input_blocks = [
            b
            for b in modal["blocks"]
            if b["type"] == "input" and b.get("block_id", "").startswith("question_block_")
        ]
        element = input_blocks[0]["element"]
        assert element["type"] == "checkboxes"

    def test_mrkdwn_option_text(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        input_blocks = [
            b
            for b in modal["blocks"]
            if b["type"] == "input" and b.get("block_id", "").startswith("question_block_")
        ]
        option = input_blocks[0]["element"]["options"][0]
        assert option["text"]["type"] == "mrkdwn"
        assert "*PostgreSQL*" in option["text"]["text"]

    def test_option_descriptions_mrkdwn(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        input_blocks = [
            b
            for b in modal["blocks"]
            if b["type"] == "input" and b.get("block_id", "").startswith("question_block_")
        ]
        option = input_blocks[0]["element"]["options"][0]
        assert option["description"]["type"] == "mrkdwn"
        assert "Relational" in option["description"]["text"]

    def test_other_option_appended(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        input_blocks = [
            b
            for b in modal["blocks"]
            if b["type"] == "input" and b.get("block_id", "").startswith("question_block_")
        ]
        options = input_blocks[0]["element"]["options"]
        assert options[-1]["value"] == "__other__"

    def test_custom_text_input_present(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        other_inputs = [
            b
            for b in modal["blocks"]
            if b["type"] == "input" and b.get("block_id", "").startswith("question_other_block_")
        ]
        assert len(other_inputs) == 1
        element = other_inputs[0]["element"]
        assert element["type"] == "plain_text_input"
        assert element["multiline"] is True
        assert other_inputs[0]["optional"] is True

    def test_input_blocks_are_optional(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        input_blocks = [b for b in modal["blocks"] if b["type"] == "input"]
        for ib in input_blocks:
            assert ib["optional"] is True

    def test_notify_on_close_enabled(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        assert modal["notify_on_close"] is True

    def test_no_actions_block_in_modal(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        actions = [b for b in modal["blocks"] if b["type"] == "actions"]
        assert len(actions) == 0

    def test_has_header_block(self):
        modal = build_question_modal(SINGLE_QUESTION, PRIVATE_META)
        headers = [b for b in modal["blocks"] if b["type"] == "header"]
        assert len(headers) == 1
        assert headers[0]["text"]["text"] == "Database"

    def test_two_questions_structure(self):
        modal = build_question_modal(TWO_QUESTIONS, PRIVATE_META)
        # Each question: header + context + input(select) + input(other) + divider = 5
        # 2 questions = 10 blocks
        assert len(modal["blocks"]) == 10


# ── build_answered_blocks ────────────────────────────────────────────


class TestBuildAnsweredBlocks:
    def test_returns_list(self):
        result = build_answered_blocks(SINGLE_QUESTION, {"0": "PostgreSQL"})
        assert isinstance(result, list)

    def test_shows_answer(self):
        result = build_answered_blocks(SINGLE_QUESTION, {"0": "PostgreSQL"})
        text = result[0]["text"]["text"]
        assert "PostgreSQL" in text
        assert ":white_check_mark:" in text

    def test_multi_answer_joined(self):
        result = build_answered_blocks(MULTI_QUESTION, {"0": ["Auth", "Caching"]})
        text = result[0]["text"]["text"]
        assert "Auth, Caching" in text

    def test_skipped_shows_skipped(self):
        result = build_answered_blocks(SINGLE_QUESTION, {}, skipped=True)
        assert len(result) == 1
        assert "skipped" in result[0]["text"]["text"].lower()

    def test_submitted_has_context_footer(self):
        result = build_answered_blocks(SINGLE_QUESTION, {"0": "PostgreSQL"})
        last = result[-1]
        assert last["type"] == "context"
        assert "submitted" in last["elements"][0]["text"].lower()

    def test_missing_answer_shows_no_answer(self):
        result = build_answered_blocks(SINGLE_QUESTION, {})
        text = result[0]["text"]["text"]
        assert "No answer" in text
        assert ":heavy_minus_sign:" in text
        assert ":white_check_mark:" not in text

    def test_none_value_shows_no_answer(self):
        """Bug fix: explicit None value should display '_No answer_' not 'None'."""
        result = build_answered_blocks(SINGLE_QUESTION, {"0": None})
        text = result[0]["text"]["text"]
        assert "No answer" in text
        assert ":heavy_minus_sign:" in text
        assert "None" not in text.replace("_No answer_", "")
