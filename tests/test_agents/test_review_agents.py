"""Tests for PR review agent definitions and registration."""

from __future__ import annotations

import pytest

from open_agent_tag.agents.review_definitions import (
    ALL_REVIEW_AGENTS,
    CODE_QUALITY_REVIEWER,
    CONTEXT_REVIEWER,
    PR_REVIEW_ORCHESTRATOR,
    PR_TRIAGE,
    REVIEW_FEEDBACK_LEARNER,
    SECURITY_REVIEWER,
    TEST_COVERAGE_REVIEWER,
    VERIFICATION_REVIEWER,
)


class TestReviewAgentRegistry:
    """Verify all review agents are registered and accessible."""

    EXPECTED_AGENTS = [
        "pr-review-orchestrator",
        "pr-triage",
        "code-quality-reviewer",
        "security-reviewer",
        "test-coverage-reviewer",
        "context-reviewer",
        "verification-reviewer",
        "review-feedback-learner",
    ]

    def test_all_review_agents_registered(self):
        for name in self.EXPECTED_AGENTS:
            assert name in ALL_REVIEW_AGENTS, f"{name} missing from ALL_REVIEW_AGENTS"

    def test_review_agents_count(self):
        assert len(ALL_REVIEW_AGENTS) == 8

    def test_review_agents_in_main_registry(self):
        from open_agent_tag.agents.definitions import ALL_SUB_AGENTS

        for name in self.EXPECTED_AGENTS:
            assert name in ALL_SUB_AGENTS, f"{name} missing from main ALL_SUB_AGENTS"

    def test_main_registry_still_has_original_agents(self):
        from open_agent_tag.agents.definitions import ALL_SUB_AGENTS

        original_agents = [
            "code-explorer",
            "slack-investigator",
            "coding-agent",
            "planning-agent",
            "pr-analyst",
        ]
        for name in original_agents:
            assert name in ALL_SUB_AGENTS, f"Original agent {name} lost after merge"


class TestReviewAgentDefinitions:
    """Verify each review agent has required fields and correct configuration."""

    def test_orchestrator_is_sonnet(self):
        assert PR_REVIEW_ORCHESTRATOR.model == "sonnet"

    def test_triage_is_haiku(self):
        assert PR_TRIAGE.model == "haiku"

    def test_verification_is_sonnet(self):
        assert VERIFICATION_REVIEWER.model == "sonnet"

    def test_feedback_learner_is_sonnet(self):
        assert REVIEW_FEEDBACK_LEARNER.model == "sonnet"

    def test_all_agents_have_descriptions(self):
        for name, agent in ALL_REVIEW_AGENTS.items():
            assert agent.description, f"{name} has empty description"
            assert len(agent.description) > 20, f"{name} description too short"

    def test_all_agents_have_prompts(self):
        for name, agent in ALL_REVIEW_AGENTS.items():
            assert agent.prompt, f"{name} has empty prompt"
            assert len(agent.prompt) > 100, f"{name} prompt too short"

    def test_all_agents_have_open_agent_tag_tools(self):
        open_agent_tag_tools = {
            "mcp__open_agent_tag__call_tool",
            "mcp__open_agent_tag__list_tools",
            "mcp__open_agent_tag__process_large_result",
        }
        for name, agent in ALL_REVIEW_AGENTS.items():
            agent_tools = set(agent.tools)
            assert open_agent_tag_tools.issubset(agent_tools), (
                f"{name} missing Open Agent Tag meta-tools: {open_agent_tag_tools - agent_tools}"
            )

    def test_feedback_learner_has_write_tools(self):
        tools = set(REVIEW_FEEDBACK_LEARNER.tools)
        assert "Read" in tools
        assert "Edit" in tools
        assert "Write" in tools
        assert "Bash" in tools

    def test_orchestrator_has_code_tools(self):
        tools = set(PR_REVIEW_ORCHESTRATOR.tools)
        assert "Read" in tools
        assert "Glob" in tools
        assert "Grep" in tools

    def test_triage_is_lightweight(self):
        """Triage agent should not have file system tools — only Open Agent Tag meta-tools."""
        tools = set(PR_TRIAGE.tools)
        assert "Read" not in tools
        assert "Write" not in tools
        assert "Edit" not in tools


class TestReviewAgentPromptContent:
    """Verify prompts contain expected instructions."""

    def test_orchestrator_mentions_triage_threshold(self):
        assert "1000" in PR_REVIEW_ORCHESTRATOR.prompt

    def test_orchestrator_mentions_post_pr_review(self):
        assert "post_pr_review" in PR_REVIEW_ORCHESTRATOR.prompt

    def test_review_agents_include_shared_guidelines(self):
        """All 4 review agents should include the shared review guidelines."""
        review_agents = [
            CODE_QUALITY_REVIEWER,
            SECURITY_REVIEWER,
            TEST_COVERAGE_REVIEWER,
            CONTEXT_REVIEWER,
        ]
        for agent in review_agents:
            assert "confidence" in agent.prompt.lower()
            assert "severity" in agent.prompt.lower()
            assert "JSON" in agent.prompt

    def test_code_quality_mentions_focus_areas(self):
        prompt = CODE_QUALITY_REVIEWER.prompt
        assert "Logic bugs" in prompt
        assert "Error handling" in prompt
        assert "Null" in prompt

    def test_security_mentions_owasp(self):
        assert "OWASP" in SECURITY_REVIEWER.prompt

    def test_test_coverage_mentions_edge_cases(self):
        assert "edge case" in TEST_COVERAGE_REVIEWER.prompt.lower()

    def test_context_mentions_backward_compat(self):
        assert "Backward compatibility" in CONTEXT_REVIEWER.prompt

    def test_verification_mentions_dedup(self):
        assert "Deduplicate" in VERIFICATION_REVIEWER.prompt or "deduplicate" in VERIFICATION_REVIEWER.prompt.lower()

    def test_feedback_learner_mentions_memory_store(self):
        assert "memory_store" in REVIEW_FEEDBACK_LEARNER.prompt

    def test_all_agents_include_truncation_guidance(self):
        for name, agent in ALL_REVIEW_AGENTS.items():
            assert "process_large_result" in agent.prompt, (
                f"{name} missing truncation guidance"
            )

    def test_all_agents_include_batch_suffix(self):
        for name, agent in ALL_REVIEW_AGENTS.items():
            assert "Batch Tool Calls" in agent.prompt, (
                f"{name} missing batch suffix"
            )
