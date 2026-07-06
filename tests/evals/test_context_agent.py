"""Eval tests for the context-reviewer agent — all languages, all levels."""

from __future__ import annotations

import pytest

from tests.evals.models import ReviewAgent

# Java
from tests.evals.scenarios.java.context import (
    CONVENTION_VIOLATION,
    CORRECT_PR_ALIGNMENT,
    GOATED_SILENT_DEPRECATION,
    PR_DESCRIPTION_MISMATCH,
    SCOPE_CREEP,
)

# Python
from tests.evals.scenarios.python.context import MISSING_MIGRATION, UNRELATED_CHANGES
from tests.evals.scenarios.python.goated import SILENT_API_CONTRACT_CHANGE

# TypeScript
from tests.evals.scenarios.typescript.context import BREAKING_API_CHANGE, WELL_SCOPED_PR
from tests.evals.scenarios.typescript.goated import SHARED_COMPONENT_BREAK

AGENT = ReviewAgent.CONTEXT


@pytest.mark.eval
@pytest.mark.eval_easy
class TestContextEasy:

    @pytest.mark.asyncio
    async def test_java_scope_creep(self, evaluate):
        result = await evaluate(SCOPE_CREEP, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_unrelated_changes(self, evaluate):
        result = await evaluate(UNRELATED_CHANGES, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )


@pytest.mark.eval
@pytest.mark.eval_beginner
class TestContextBeginner:

    @pytest.mark.asyncio
    async def test_java_convention_violation(self, evaluate):
        result = await evaluate(CONVENTION_VIOLATION, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"


@pytest.mark.eval
@pytest.mark.eval_medium
class TestContextMedium:

    @pytest.mark.asyncio
    async def test_java_description_mismatch(self, evaluate):
        result = await evaluate(PR_DESCRIPTION_MISMATCH, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_missing_migration(self, evaluate):
        result = await evaluate(MISSING_MIGRATION, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_ts_breaking_api_change(self, evaluate):
        result = await evaluate(BREAKING_API_CHANGE, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )


@pytest.mark.eval
@pytest.mark.eval_advanced
class TestContextFalsePositives:
    """Pure FP tests — well-scoped PRs that should produce zero egregious noise."""

    @pytest.mark.asyncio
    async def test_java_aligned_pr_no_noise(self, evaluate):
        result = await evaluate(CORRECT_PR_ALIGNMENT, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_ts_well_scoped_pr_no_noise(self, evaluate):
        result = await evaluate(WELL_SCOPED_PR, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_goated
class TestContextGoated:

    @pytest.mark.asyncio
    async def test_java_silent_deprecation(self, evaluate):
        result = await evaluate(GOATED_SILENT_DEPRECATION, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_python_silent_api_contract_change(self, evaluate):
        result = await evaluate(SILENT_API_CONTRACT_CHANGE, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_ts_shared_component_break(self, evaluate):
        result = await evaluate(SHARED_COMPONENT_BREAK, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
