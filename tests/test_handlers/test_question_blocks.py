"""Tests for strike/handlers/question_blocks.py — Block Kit builders."""

from __future__ import annotations

import pytest

from strike.handlers.question_blocks import build_question_blocks, build_answered_blocks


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


# ── build_question_blocks ─────────────────────────────────────────────


class TestBuildQuestionBlocks:

    def test_returns_list(self):
        result = build_question_blocks(SINGLE_QUESTION, "123.456")
        assert isinstance(result, list)

    def test_single_question_has_expected_block_count(self):
        # section + actions(radio) + input(other) + context + actions(submit/skip)
        result = build_question_blocks(SINGLE_QUESTION, "123.456")
        assert len(result) == 5

    def test_two_questions_has_expected_block_count(self):
        # 2 * (section + actions + input) + context + actions = 8
        result = build_question_blocks(TWO_QUESTIONS, "123.456")
        assert len(result) == 8

    def test_header_appears_in_section(self):
        result = build_question_blocks(SINGLE_QUESTION, "123.456")
        section = result[0]
        assert section["type"] == "section"
        assert "*Database*" in section["text"]["text"]
        assert "Which database" in section["text"]["text"]

    def test_radio_buttons_for_single_select(self):
        result = build_question_blocks(SINGLE_QUESTION, "123.456")
        actions_block = result[1]
        element = actions_block["elements"][0]
        assert element["type"] == "radio_buttons"
        assert element["action_id"] == "question_select_0"

    def test_checkboxes_for_multi_select(self):
        result = build_question_blocks(MULTI_QUESTION, "123.456")
        actions_block = result[1]
        element = actions_block["elements"][0]
        assert element["type"] == "checkboxes"

    def test_other_option_always_appended(self):
        result = build_question_blocks(SINGLE_QUESTION, "123.456")
        actions_block = result[1]
        options = actions_block["elements"][0]["options"]
        last_option = options[-1]
        assert last_option["value"] == "__other__"
        assert last_option["text"]["text"] == "Other"

    def test_options_count_includes_other(self):
        result = build_question_blocks(SINGLE_QUESTION, "123.456")
        options = result[1]["elements"][0]["options"]
        # 2 user options + 1 "Other"
        assert len(options) == 3

    def test_other_text_input_present(self):
        result = build_question_blocks(SINGLE_QUESTION, "123.456")
        input_block = result[2]
        assert input_block["type"] == "input"
        assert input_block["optional"] is True
        assert input_block["element"]["action_id"] == "question_other_input_0"

    def test_caution_context_block(self):
        result = build_question_blocks(SINGLE_QUESTION, "123.456")
        context_block = result[-2]
        assert context_block["type"] == "context"
        assert ":warning:" in context_block["elements"][0]["text"]

    def test_submit_and_skip_buttons(self):
        result = build_question_blocks(SINGLE_QUESTION, "123.456")
        actions = result[-1]
        assert actions["type"] == "actions"
        assert len(actions["elements"]) == 2

        submit = actions["elements"][0]
        assert submit["action_id"] == "question_submit"
        assert submit["style"] == "primary"
        assert submit["value"] == "123.456"

        skip = actions["elements"][1]
        assert skip["action_id"] == "question_skip"

    def test_long_label_truncated(self):
        long_label = "A" * 100
        questions = [
            {
                "question": "Pick one",
                "header": "Test",
                "options": [{"label": long_label, "description": "desc"}],
            }
        ]
        result = build_question_blocks(questions, "ts")
        option_text = result[1]["elements"][0]["options"][0]["text"]["text"]
        assert len(option_text) <= 75


# ── build_answered_blocks ─────────────────────────────────────────────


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
        result = build_answered_blocks(
            MULTI_QUESTION, {"0": ["Auth", "Caching"]}
        )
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
