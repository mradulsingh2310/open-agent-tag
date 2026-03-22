"""Eval test configuration — fixtures, markers, eval helper."""

from __future__ import annotations

import pytest

from tests.evals.judge import judge_review
from tests.evals.models import EvalResult, ReviewAgent, ReviewScenario
from tests.evals.report import print_verdict
from tests.evals.runner import run_agent


def pytest_configure(config):
    config.addinivalue_line("markers", "eval: LLM-as-judge review quality eval tests")
    config.addinivalue_line("markers", "eval_easy: easy difficulty eval")
    config.addinivalue_line("markers", "eval_beginner: beginner difficulty eval")
    config.addinivalue_line("markers", "eval_medium: medium difficulty eval")
    config.addinivalue_line("markers", "eval_advanced: advanced difficulty eval")
    config.addinivalue_line("markers", "eval_goated: goated difficulty eval")
    config.addinivalue_line("markers", "eval_absolutely_goated: absolutely goated difficulty eval")


@pytest.fixture(scope="session")
def anthropic_api_key() -> str:
    """Placeholder — evals use Claude Code CLI (Max plan), not the API key."""
    return "unused-evals-use-max-plan"


@pytest.fixture
def evaluate():
    """Fixture that returns an async helper to run agent + judge + print all steps.

    Usage in tests:
        result = await evaluate(scenario, agent)
        assert not result.false_negatives
    """

    async def _evaluate(
        scenario: ReviewScenario,
        agent: ReviewAgent,
    ) -> EvalResult:
        # Step 1: Run the review agent (prints thinking/text/tool steps live)
        findings_json = await run_agent(scenario, agent, "unused")

        # Step 2: Run the judge (prints thinking/reasoning steps live)
        result = await judge_review(scenario, agent.value, findings_json, "unused")

        # Step 3: Print final verdict summary
        print_verdict(result)

        return result

    return _evaluate
