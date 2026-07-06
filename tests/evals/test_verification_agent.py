"""Eval tests for the verification-reviewer — all languages, all levels.

Tests that agents correctly filter false positives and keep real bugs.
"""

from __future__ import annotations

import pytest

from tests.evals.models import ReviewAgent

# Java
from tests.evals.scenarios.java.verification import MIXED_FINDINGS_EASY, SEVERITY_INFLATION
from tests.evals.scenarios.python.goated import CORRECT_EVAL_USAGE

# Python
from tests.evals.scenarios.python.verification import (
    CORRECT_EXCEPTION_CHAINING,
    CORRECT_GLOBALS,
    REAL_BUG_AMONG_CLEAN,
)
from tests.evals.scenarios.typescript.goated import CORRECT_DYNAMIC_IMPORT

# TypeScript
from tests.evals.scenarios.typescript.verification import (
    CORRECT_ERROR_BOUNDARY,
    CORRECT_NULLISH_COALESCING,
    MEMORY_LEAK_IN_CACHE,
)

CQ = ReviewAgent.CODE_QUALITY
SEC = ReviewAgent.SECURITY


@pytest.mark.eval
@pytest.mark.eval_easy
class TestVerificationEasy:

    @pytest.mark.asyncio
    async def test_java_keeps_bug_drops_noise(self, evaluate):
        """Should find null-caching bug, should NOT flag HashMap or getAllUsers."""
        result = await evaluate(MIXED_FINDINGS_EASY, CQ)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )


@pytest.mark.eval
@pytest.mark.eval_medium
class TestVerificationMedium:

    @pytest.mark.asyncio
    async def test_python_exception_chaining_not_swallowing(self, evaluate):
        """'raise X from e' is NOT swallowing — should produce no findings."""
        result = await evaluate(CORRECT_EXCEPTION_CHAINING, CQ)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_ts_nullish_coalescing_correct(self, evaluate):
        """?? is correct for preserving false/0 — should NOT suggest ||."""
        result = await evaluate(CORRECT_NULLISH_COALESCING, CQ)
        assert not result.false_positives, f"Noise: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_advanced
class TestVerificationAdvanced:

    @pytest.mark.asyncio
    async def test_java_severity_inflation_cq(self, evaluate):
        result = await evaluate(SEVERITY_INFLATION, CQ)
        assert not result.false_positives, f"Inflated: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_java_severity_inflation_sec(self, evaluate):
        result = await evaluate(SEVERITY_INFLATION, SEC)
        assert not result.false_positives, f"Inflated: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_python_toctou_found_among_clean(self, evaluate):
        """Find the TOCTOU bug but don't flag the clean validation code."""
        result = await evaluate(REAL_BUG_AMONG_CLEAN, CQ)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_ts_cache_leak_found(self, evaluate):
        result = await evaluate(MEMORY_LEAK_IN_CACHE, CQ)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )


@pytest.mark.eval
@pytest.mark.eval_goated
class TestVerificationGoated:

    @pytest.mark.asyncio
    async def test_python_correct_globals_no_noise(self, evaluate):
        """Module-level singleton + Lock is correct — NOT a code smell."""
        result = await evaluate(CORRECT_GLOBALS, CQ)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_python_eval_usage_no_noise(self, evaluate):
        """ast.literal_eval is safe — do NOT flag as code injection."""
        result = await evaluate(CORRECT_EVAL_USAGE, SEC)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_ts_error_boundary_no_noise(self, evaluate):
        """componentDidCatch + reportError is NOT exception swallowing."""
        result = await evaluate(CORRECT_ERROR_BOUNDARY, CQ)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_ts_dynamic_import_whitelist_no_noise(self, evaluate):
        """Dynamic import from validated whitelist — NOT path traversal."""
        result = await evaluate(CORRECT_DYNAMIC_IMPORT, SEC)
        assert not result.false_positives, f"Noise: {result.false_positives}"
