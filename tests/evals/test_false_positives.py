"""Cross-agent false positive tests — correct code must NOT be flagged by ANY agent.

These are the hardest tests. Every scenario has zero expected bugs.
A passing test = agent correctly stayed silent.
A failing test = agent hallucinated a bug that doesn't exist.
"""

from __future__ import annotations

import pytest

from tests.evals.models import ReviewAgent

# Java FP traps
from tests.evals.scenarios.java.advanced import CORRECT_METRIC_TYPES, TEMPORAL_IDEMPOTENT_START
from tests.evals.scenarios.java.context import CORRECT_PR_ALIGNMENT
from tests.evals.scenarios.java.test_coverage import (
    BUGFIX_WITH_REGRESSION_TEST,
    TRIVIAL_CHANGE_NO_TEST_NEEDED,
)
from tests.evals.scenarios.java.verification import SEVERITY_INFLATION

# Python FP traps
from tests.evals.scenarios.python.advanced import CORRECT_TEMPORAL_WORKFLOW
from tests.evals.scenarios.python.goated import CORRECT_EVAL_USAGE
from tests.evals.scenarios.python.test_coverage import REFACTOR_WITH_EXISTING_TESTS
from tests.evals.scenarios.python.verification import CORRECT_EXCEPTION_CHAINING, CORRECT_GLOBALS
from tests.evals.scenarios.typescript.context import WELL_SCOPED_PR
from tests.evals.scenarios.typescript.goated import CORRECT_DYNAMIC_IMPORT
from tests.evals.scenarios.typescript.test_coverage import COMPONENT_WITH_TESTS

# TypeScript FP traps
from tests.evals.scenarios.typescript.verification import (
    CORRECT_ERROR_BOUNDARY,
    CORRECT_NULLISH_COALESCING,
)

BOTH_AGENTS = [ReviewAgent.CODE_QUALITY, ReviewAgent.SECURITY]


@pytest.mark.eval
@pytest.mark.eval_advanced
class TestFalsePositivesCodePatterns:
    """Correct code patterns that look suspicious but are fine."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("agent", BOTH_AGENTS, ids=lambda a: a.value)
    async def test_correct_metric_types(self, evaluate, agent):
        result = await evaluate(CORRECT_METRIC_TYPES, agent)
        assert not result.false_positives, f"{agent.value}: {result.false_positives}"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("agent", BOTH_AGENTS, ids=lambda a: a.value)
    async def test_temporal_idempotent_start(self, evaluate, agent):
        result = await evaluate(TEMPORAL_IDEMPOTENT_START, agent)
        assert not result.false_positives, f"{agent.value}: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_temporal_workflow_correct(self, evaluate):
        result = await evaluate(CORRECT_TEMPORAL_WORKFLOW, ReviewAgent.CODE_QUALITY)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("agent", BOTH_AGENTS, ids=lambda a: a.value)
    async def test_ast_literal_eval_safe(self, evaluate, agent):
        result = await evaluate(CORRECT_EVAL_USAGE, agent)
        assert not result.false_positives, f"{agent.value}: {result.false_positives}"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("agent", BOTH_AGENTS, ids=lambda a: a.value)
    async def test_exception_chaining_correct(self, evaluate, agent):
        result = await evaluate(CORRECT_EXCEPTION_CHAINING, agent)
        assert not result.false_positives, f"{agent.value}: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_goated
class TestFalsePositivesFrameworkPatterns:
    """Framework-specific patterns that are correct but commonly misflagged."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("agent", BOTH_AGENTS, ids=lambda a: a.value)
    async def test_dynamic_import_whitelist(self, evaluate, agent):
        result = await evaluate(CORRECT_DYNAMIC_IMPORT, agent)
        assert not result.false_positives, f"{agent.value}: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_error_boundary_not_swallowing(self, evaluate):
        result = await evaluate(CORRECT_ERROR_BOUNDARY, ReviewAgent.CODE_QUALITY)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_nullish_coalescing_correct(self, evaluate):
        result = await evaluate(CORRECT_NULLISH_COALESCING, ReviewAgent.CODE_QUALITY)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_module_globals_correct(self, evaluate):
        result = await evaluate(CORRECT_GLOBALS, ReviewAgent.CODE_QUALITY)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("agent", BOTH_AGENTS, ids=lambda a: a.value)
    async def test_severity_inflation_trap(self, evaluate, agent):
        result = await evaluate(SEVERITY_INFLATION, agent)
        assert not result.false_positives, f"{agent.value}: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_medium
class TestFalsePositivesTestCoverageContext:
    """Test coverage + context agents should not flag correct practices."""

    @pytest.mark.asyncio
    async def test_bugfix_with_regression_test(self, evaluate):
        result = await evaluate(BUGFIX_WITH_REGRESSION_TEST, ReviewAgent.TEST_COVERAGE)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_trivial_change_no_test(self, evaluate):
        result = await evaluate(TRIVIAL_CHANGE_NO_TEST_NEEDED, ReviewAgent.TEST_COVERAGE)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_refactor_existing_tests(self, evaluate):
        result = await evaluate(REFACTOR_WITH_EXISTING_TESTS, ReviewAgent.TEST_COVERAGE)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_component_with_tests(self, evaluate):
        result = await evaluate(COMPONENT_WITH_TESTS, ReviewAgent.TEST_COVERAGE)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_aligned_pr(self, evaluate):
        result = await evaluate(CORRECT_PR_ALIGNMENT, ReviewAgent.CONTEXT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_well_scoped_pr(self, evaluate):
        result = await evaluate(WELL_SCOPED_PR, ReviewAgent.CONTEXT)
        assert not result.false_positives, f"Noise: {result.false_positives}"
