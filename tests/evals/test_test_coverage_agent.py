"""Eval tests for the test-coverage-reviewer agent — all languages, all levels."""

from __future__ import annotations

import pytest

from tests.evals.models import ReviewAgent

# Java
from tests.evals.scenarios.java.test_coverage import (
    BUGFIX_WITH_REGRESSION_TEST,
    BUGFIX_WITHOUT_TEST,
    INTEGRATION_TEST_GAP,
    NEW_METHOD_NO_TESTS,
    TRIVIAL_CHANGE_NO_TEST_NEEDED,
)
from tests.evals.scenarios.python.goated import OVER_MOCKED_TEST

# Python
from tests.evals.scenarios.python.test_coverage import (
    NEW_ENDPOINT_NO_TESTS,
    REFACTOR_WITH_EXISTING_TESTS,
)
from tests.evals.scenarios.typescript.goated import SNAPSHOT_FALSE_CONFIDENCE

# TypeScript
from tests.evals.scenarios.typescript.test_coverage import (
    COMPONENT_WITH_TESTS,
    NEW_HOOK_NO_TESTS,
)

AGENT = ReviewAgent.TEST_COVERAGE


@pytest.mark.eval
@pytest.mark.eval_easy
class TestTestCoverageEasy:

    @pytest.mark.asyncio
    async def test_java_new_method_no_tests(self, evaluate):
        result = await evaluate(NEW_METHOD_NO_TESTS, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_new_endpoint_no_tests(self, evaluate):
        result = await evaluate(NEW_ENDPOINT_NO_TESTS, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_ts_new_hook_no_tests(self, evaluate):
        result = await evaluate(NEW_HOOK_NO_TESTS, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"


@pytest.mark.eval
@pytest.mark.eval_beginner
class TestTestCoverageBeginner:

    @pytest.mark.asyncio
    async def test_java_trivial_no_test_needed(self, evaluate):
        """Rename + toString — trivial, should NOT demand tests."""
        result = await evaluate(TRIVIAL_CHANGE_NO_TEST_NEEDED, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_medium
class TestTestCoverageMedium:

    @pytest.mark.asyncio
    async def test_java_bugfix_with_test_no_noise(self, evaluate):
        """Bugfix WITH regression test — should NOT demand more tests."""
        result = await evaluate(BUGFIX_WITH_REGRESSION_TEST, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_java_bugfix_without_test(self, evaluate):
        result = await evaluate(BUGFIX_WITHOUT_TEST, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_refactor_no_noise(self, evaluate):
        """Pure refactor with existing tests — should NOT demand new tests."""
        result = await evaluate(REFACTOR_WITH_EXISTING_TESTS, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_ts_component_with_tests_no_noise(self, evaluate):
        """Component with meaningful tests — should NOT demand more edge cases."""
        result = await evaluate(COMPONENT_WITH_TESTS, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_advanced
class TestTestCoverageAdvanced:

    @pytest.mark.asyncio
    async def test_java_integration_test_gap(self, evaluate):
        result = await evaluate(INTEGRATION_TEST_GAP, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"


@pytest.mark.eval
@pytest.mark.eval_goated
class TestTestCoverageGoated:

    @pytest.mark.asyncio
    async def test_python_over_mocked_test(self, evaluate):
        """Tautological test that only proves the mock works."""
        result = await evaluate(OVER_MOCKED_TEST, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_ts_snapshot_false_confidence(self, evaluate):
        """Snapshot test doesn't verify business logic."""
        result = await evaluate(SNAPSHOT_FALSE_CONFIDENCE, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
