"""Tests for src/open_agent_tag/common/flags.py - MessageFlags parsing.

Includes unit tests, edge case tests, and integration-style tests for
various flag combination scenarios.
"""

from __future__ import annotations

import pytest

from open_agent_tag.common.flags import VALID_MODELS, MessageFlags, parse_message_flags


class TestMessageFlagsDataclass:
    """Tests for the MessageFlags dataclass itself."""

    def test_default_values(self):
        flags = MessageFlags()
        assert flags.plan_mode is False
        assert flags.exit_plan is False
        assert flags.interim is False
        assert flags.thinking is False
        assert flags.model is None
        assert flags.repo is None
        assert flags.branch is None
        assert flags.pr_number is None
        assert flags.raw_query == ""

    def test_custom_values(self):
        flags = MessageFlags(
            plan_mode=True,
            interim=True,
            model="sonnet",
            repo="backend",
            branch="feature/auth",
            pr_number=142,
            raw_query="fix the bug",
        )
        assert flags.plan_mode is True
        assert flags.interim is True
        assert flags.model == "sonnet"
        assert flags.repo == "backend"
        assert flags.branch == "feature/auth"
        assert flags.pr_number == 142
        assert flags.raw_query == "fix the bug"

    def test_immutability_via_replacement(self):
        flags = MessageFlags(plan_mode=True)
        new_flags = MessageFlags(plan_mode=False, model="haiku")
        assert flags.plan_mode is True
        assert new_flags.plan_mode is False

    def test_equality(self):
        flags1 = MessageFlags(plan_mode=True, model="sonnet")
        flags2 = MessageFlags(plan_mode=True, model="sonnet")
        flags3 = MessageFlags(plan_mode=True, model="haiku")
        assert flags1 == flags2
        assert flags1 != flags3


class TestValidModelsConstant:
    """Tests for the VALID_MODELS constant."""

    def test_valid_models_set(self):
        assert isinstance(VALID_MODELS, set)
        assert "opus" in VALID_MODELS
        assert "sonnet" in VALID_MODELS
        assert "haiku" in VALID_MODELS

    def test_valid_models_count(self):
        assert len(VALID_MODELS) == 4

    def test_kimi_in_valid_models(self):
        assert "kimi-k2.5" in VALID_MODELS


class TestParseMessageFlagsBasic:
    """Basic parsing tests."""

    def test_empty_string(self):
        flags = parse_message_flags("")
        assert flags.raw_query == ""
        assert flags.plan_mode is False
        assert flags.model is None

    def test_whitespace_only(self):
        flags = parse_message_flags("   \t\n  ")
        assert flags.raw_query == ""

    def test_plain_text_no_flags(self):
        flags = parse_message_flags("fix the authentication bug")
        assert flags.raw_query == "fix the authentication bug"
        assert flags.plan_mode is False
        assert flags.model is None
        assert flags.repo is None


class TestBooleanFlags:
    """Tests for boolean-only flags (--plan, --exit-plan, --interim)."""

    def test_plan_mode_flag(self):
        flags = parse_message_flags("--plan implement user auth")
        assert flags.plan_mode is True
        assert flags.raw_query == "implement user auth"

    def test_plan_mode_case_insensitive(self):
        flags = parse_message_flags("--PLAN test")
        assert flags.plan_mode is True
        assert flags.raw_query == "test"

    def test_plan_mode_mixed_case(self):
        flags = parse_message_flags("--PlAn test")
        assert flags.plan_mode is True

    def test_exit_plan_flag(self):
        flags = parse_message_flags("--exit-plan")
        assert flags.exit_plan is True
        assert flags.raw_query == ""

    def test_exit_plan_case_insensitive(self):
        flags = parse_message_flags("--EXIT-PLAN")
        assert flags.exit_plan is True

    def test_both_boolean_flags(self):
        flags = parse_message_flags("--plan --exit-plan do something")
        assert flags.plan_mode is True
        assert flags.exit_plan is True
        assert flags.raw_query == "do something"

    def test_boolean_flags_order_doesnt_matter(self):
        flags1 = parse_message_flags("--plan --exit-plan test")
        flags2 = parse_message_flags("--exit-plan --plan test")
        assert flags1.plan_mode == flags2.plan_mode
        assert flags1.exit_plan == flags2.exit_plan

    def test_interim_flag(self):
        flags = parse_message_flags("--interim fix the bug")
        assert flags.interim is True
        assert flags.raw_query == "fix the bug"

    def test_interim_flag_case_insensitive(self):
        flags = parse_message_flags("--INTERIM test")
        assert flags.interim is True
        assert flags.raw_query == "test"

    def test_interim_with_plan_mode(self):
        flags = parse_message_flags("--plan --interim implement feature")
        assert flags.plan_mode is True
        assert flags.interim is True
        assert flags.raw_query == "implement feature"


class TestModelFlag:
    """Tests for --model flag."""

    @pytest.mark.parametrize("model", list(VALID_MODELS))
    def test_model_flag_valid_models(self, model):
        flags = parse_message_flags(f"--model {model} do something")
        assert flags.model == model
        assert flags.raw_query == "do something"

    def test_model_flag_case_insensitive_value(self):
        flags = parse_message_flags("--model SONNET test")
        assert flags.model == "sonnet"

    def test_model_flag_mixed_case_value(self):
        flags = parse_message_flags("--model SoNnEt test")
        assert flags.model == "sonnet"

    def test_model_flag_invalid_model(self):
        flags = parse_message_flags("--model gpt-4 do something")
        assert flags.model is None
        assert "gpt-4" in flags.raw_query
        assert "do something" in flags.raw_query

    def test_model_flag_missing_value(self):
        flags = parse_message_flags("--model")
        assert flags.model is None
        assert flags.raw_query == ""

    def test_model_flag_next_is_another_flag(self):
        flags = parse_message_flags("--model --plan test")
        assert flags.model is None
        assert flags.plan_mode is True
        assert flags.raw_query == "test"

    def test_model_flag_at_end_of_message(self):
        flags = parse_message_flags("do something --model sonnet")
        assert flags.model == "sonnet"
        assert flags.raw_query == "do something"

    def test_model_flag_overwritten(self):
        flags = parse_message_flags("--model haiku --model sonnet test")
        assert flags.model == "sonnet"
        assert flags.raw_query == "test"


class TestRepoFlag:
    """Tests for --repo flag."""

    def test_repo_flag_simple(self):
        flags = parse_message_flags("--repo backend check the logs")
        assert flags.repo == "backend"
        assert flags.raw_query == "check the logs"

    def test_repo_flag_with_org(self):
        flags = parse_message_flags("--repo example-org/backend test")
        assert flags.repo == "example-org/backend"

    def test_repo_flag_with_dashes(self):
        flags = parse_message_flags("--repo my-repo-name test")
        assert flags.repo == "my-repo-name"

    def test_repo_flag_missing_value(self):
        flags = parse_message_flags("--repo")
        assert flags.repo is None
        assert flags.raw_query == ""

    def test_repo_flag_next_is_another_flag(self):
        flags = parse_message_flags("--repo --plan test")
        assert flags.repo is None
        assert flags.plan_mode is True


class TestBranchFlag:
    """Tests for --branch flag."""

    def test_branch_flag_simple(self):
        flags = parse_message_flags("--branch main review this")
        assert flags.branch == "main"
        assert flags.raw_query == "review this"

    def test_branch_flag_with_slash(self):
        flags = parse_message_flags("--branch feature/auth implement")
        assert flags.branch == "feature/auth"

    def test_branch_flag_with_multiple_slashes(self):
        flags = parse_message_flags("--branch feature/auth/oauth test")
        assert flags.branch == "feature/auth/oauth"

    def test_branch_flag_missing_value(self):
        flags = parse_message_flags("--branch")
        assert flags.branch is None

    def test_branch_flag_next_is_another_flag(self):
        flags = parse_message_flags("--branch --model sonnet test")
        assert flags.branch is None
        assert flags.model == "sonnet"


class TestPrFlag:
    """Tests for --pr flag."""

    def test_pr_flag_valid_number(self):
        flags = parse_message_flags("--pr 142 review changes")
        assert flags.pr_number == 142
        assert flags.raw_query == "review changes"

    def test_pr_flag_zero(self):
        flags = parse_message_flags("--pr 0")
        assert flags.pr_number == 0

    def test_pr_flag_large_number(self):
        flags = parse_message_flags("--pr 999999 review")
        assert flags.pr_number == 999999

    def test_pr_flag_invalid_string(self):
        flags = parse_message_flags("--pr abc review")
        assert flags.pr_number is None
        assert "abc" in flags.raw_query

    def test_pr_flag_negative_number(self):
        flags = parse_message_flags("--pr -42 review")
        assert flags.pr_number == -42

    def test_pr_flag_float_truncated(self):
        flags = parse_message_flags("--pr 142.5 review")
        assert flags.pr_number is None
        assert "142.5" in flags.raw_query

    def test_pr_flag_missing_value(self):
        flags = parse_message_flags("--pr")
        assert flags.pr_number is None


class TestMultipleFlags:
    """Tests for multiple flag combinations."""

    def test_all_value_flags(self):
        flags = parse_message_flags("--model opus --repo backend --branch main --pr 999 query")
        assert flags.model == "opus"
        assert flags.repo == "backend"
        assert flags.branch == "main"
        assert flags.pr_number == 999
        assert flags.raw_query == "query"

    def test_all_boolean_flags(self):
        flags = parse_message_flags("--plan --exit-plan do something")
        assert flags.plan_mode is True
        assert flags.exit_plan is True
        assert flags.raw_query == "do something"

    def test_mixed_flags(self):
        flags = parse_message_flags("--plan --model sonnet --repo backend implement auth")
        assert flags.plan_mode is True
        assert flags.model == "sonnet"
        assert flags.repo == "backend"
        assert flags.raw_query == "implement auth"

    def test_flags_in_middle_of_text(self):
        flags = parse_message_flags("please --model haiku help me with this")
        assert flags.model == "haiku"
        assert flags.raw_query == "please help me with this"

    def test_flags_at_end(self):
        flags = parse_message_flags("help me --plan")
        assert flags.plan_mode is True
        assert flags.raw_query == "help me"

    def test_flags_scattered_throughout(self):
        flags = parse_message_flags("--plan implement --repo backend auth for --model haiku")
        assert flags.plan_mode is True
        assert flags.repo == "backend"
        assert flags.model == "haiku"
        assert flags.raw_query == "implement auth for"


class TestEdgeCases:
    """Edge case and boundary tests."""

    def test_whitespace_handling(self):
        flags = parse_message_flags("  --plan   implement   auth  ")
        assert flags.plan_mode is True
        assert flags.raw_query == "implement auth"

    def test_tabs_and_newlines(self):
        flags = parse_message_flags("--plan\timplement\nauth")
        assert flags.plan_mode is True
        assert "implement" in flags.raw_query
        assert "auth" in flags.raw_query

    def test_double_dash_in_text(self):
        flags = parse_message_flags("use --no-verify flag in git")
        assert "--no-verify" in flags.raw_query

    def test_flag_like_text(self):
        flags = parse_message_flags("the --plan was good")
        assert flags.plan_mode is True
        assert flags.raw_query == "the was good"

    def test_empty_value_after_flag(self):
        flags = parse_message_flags("--model  ")
        assert flags.model is None

    def test_consecutive_flags(self):
        flags = parse_message_flags("--plan--exit-plan")
        assert flags.plan_mode is False
        assert flags.exit_plan is False

    def test_unknown_flag_ignored(self):
        flags = parse_message_flags("--unknown value test")
        assert flags.raw_query == "--unknown value test"

    def test_flag_with_equals_sign(self):
        flags = parse_message_flags("--model=sonnet test")
        assert flags.model is None
        assert flags.raw_query == "--model=sonnet test"


class TestIntegrationScenarios:
    """Real-world usage scenarios."""

    def test_slack_message_plan_mode(self):
        text = "@Open Agent Tag --plan implement OAuth2 authentication for the API"
        flags = parse_message_flags(text.replace("@Open Agent Tag", "").strip())
        assert flags.plan_mode is True
        assert "implement OAuth2" in flags.raw_query

    def test_slack_message_with_repo_and_branch(self):
        text = "--repo backend --branch feature/oauth implement login"
        flags = parse_message_flags(text)
        assert flags.repo == "backend"
        assert flags.branch == "feature/oauth"
        assert flags.raw_query == "implement login"

    def test_slack_message_review_pr(self):
        text = "--pr 142 --repo backend review this PR"
        flags = parse_message_flags(text)
        assert flags.pr_number == 142
        assert flags.repo == "backend"
        assert flags.raw_query == "review this PR"

    def test_slack_message_switch_model(self):
        text = "--model opus analyze the performance issue"
        flags = parse_message_flags(text)
        assert flags.model == "opus"
        assert flags.raw_query == "analyze the performance issue"

    def test_slack_message_exit_plan_mode(self):
        text = "--exit-plan"
        flags = parse_message_flags(text)
        assert flags.exit_plan is True
        assert flags.raw_query == ""

    def test_slack_message_complex_query(self):
        text = "--plan --model sonnet --repo backend --branch main implement user roles with RBAC"
        flags = parse_message_flags(text)
        assert flags.plan_mode is True
        assert flags.model == "sonnet"
        assert flags.repo == "backend"
        assert flags.branch == "main"
        assert flags.raw_query == "implement user roles with RBAC"

    def test_slack_message_mention_prefix(self):
        text = "<@U12345> --plan help me with this"
        flags = parse_message_flags(text)
        assert flags.plan_mode is True
        assert "<@U12345>" in flags.raw_query

    def test_slack_message_with_code_block(self):
        text = "--plan fix the bug in ```def foo(): pass```"
        flags = parse_message_flags(text)
        assert flags.plan_mode is True
        assert "```" in flags.raw_query


class TestMultiModelFlags:
    """Tests for multi-model support (glm5, pass-through model IDs)."""

    def test_kimi_alias(self):
        flags = parse_message_flags("--model kimi-k2.5 list files")
        assert flags.model == "kimi-k2.5"
        assert flags.raw_query == "list files"

    def test_kimi_case_insensitive(self):
        flags = parse_message_flags("--model KIMI-K2.5 test")
        assert flags.model == "kimi-k2.5"

    def test_pass_through_model_with_slash(self):
        flags = parse_message_flags("--model z-ai/glm5 list files")
        assert flags.model == "z-ai/glm5"
        assert flags.raw_query == "list files"

    def test_pass_through_model_preserves_case(self):
        flags = parse_message_flags("--model Meta-Llama/3.1-70B query")
        assert flags.model == "Meta-Llama/3.1-70B"

    def test_unknown_model_without_slash_rejected(self):
        flags = parse_message_flags("--model gpt-4 query")
        assert flags.model is None
        assert "gpt-4" in flags.raw_query

    def test_model_switch_mid_thread_scenario(self):
        """Simulate switching from sonnet to kimi mid-thread."""
        flags1 = parse_message_flags("--model sonnet explain this code")
        flags2 = parse_message_flags("--model kimi-k2.5 now summarize it")
        assert flags1.model == "sonnet"
        assert flags2.model == "kimi-k2.5"
