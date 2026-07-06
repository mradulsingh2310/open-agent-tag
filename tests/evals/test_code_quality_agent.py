"""Eval tests for the code-quality-reviewer agent — all languages, all levels."""

from __future__ import annotations

import pytest

from tests.evals.models import ReviewAgent
from tests.evals.scenarios.java.advanced import CORRECT_METRIC_TYPES, TEMPORAL_IDEMPOTENT_START
from tests.evals.scenarios.java.beginner import NPE_CHAIN

# Java
from tests.evals.scenarios.java.easy import UNCLOSED_RESOURCE
from tests.evals.scenarios.java.goated import STREAM_DATA_LOSS
from tests.evals.scenarios.java.medium import (
    RACE_CONDITION_CHECK_THEN_ACT,
    TRANSACTION_ROLLBACK_COUPLING,
)
from tests.evals.scenarios.java.verification import MIXED_FINDINGS_EASY, SEVERITY_INFLATION
from tests.evals.scenarios.python.advanced import CORRECT_TEMPORAL_WORKFLOW
from tests.evals.scenarios.python.beginner import MUTABLE_DEFAULT_ARG

# Python
from tests.evals.scenarios.python.easy import SILENT_EXCEPTION_SWALLOW
from tests.evals.scenarios.python.goated import ASYNC_GENERATOR_LEAK, CORRECT_EVAL_USAGE
from tests.evals.scenarios.python.medium import ASYNC_CONTEXT_LEAK
from tests.evals.scenarios.python.verification import (
    CORRECT_EXCEPTION_CHAINING,
    CORRECT_GLOBALS,
    REAL_BUG_AMONG_CLEAN,
)
from tests.evals.scenarios.typescript.advanced import RACE_CONDITION_REACT
from tests.evals.scenarios.typescript.beginner import TYPE_COERCION_BUG

# TypeScript
from tests.evals.scenarios.typescript.easy import MISSING_AWAIT
from tests.evals.scenarios.typescript.goated import CORRECT_DYNAMIC_IMPORT
from tests.evals.scenarios.typescript.medium import REACT_USEEFFECT_CLEANUP
from tests.evals.scenarios.typescript.verification import (
    CORRECT_ERROR_BOUNDARY,
    CORRECT_NULLISH_COALESCING,
    MEMORY_LEAK_IN_CACHE,
)

AGENT = ReviewAgent.CODE_QUALITY


@pytest.mark.eval
@pytest.mark.eval_easy
class TestCodeQualityEasy:

    @pytest.mark.asyncio
    async def test_java_unclosed_resource(self, evaluate):
        result = await evaluate(UNCLOSED_RESOURCE, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_silent_exception(self, evaluate):
        result = await evaluate(SILENT_EXCEPTION_SWALLOW, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_ts_missing_await(self, evaluate):
        result = await evaluate(MISSING_AWAIT, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )


@pytest.mark.eval
@pytest.mark.eval_beginner
class TestCodeQualityBeginner:

    @pytest.mark.asyncio
    async def test_java_npe_chain(self, evaluate):
        result = await evaluate(NPE_CHAIN, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_mutable_default(self, evaluate):
        result = await evaluate(MUTABLE_DEFAULT_ARG, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_ts_type_coercion(self, evaluate):
        result = await evaluate(TYPE_COERCION_BUG, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )


@pytest.mark.eval
@pytest.mark.eval_medium
class TestCodeQualityMedium:

    @pytest.mark.asyncio
    async def test_java_transaction_coupling(self, evaluate):
        result = await evaluate(TRANSACTION_ROLLBACK_COUPLING, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_java_race_condition(self, evaluate):
        result = await evaluate(RACE_CONDITION_CHECK_THEN_ACT, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_async_context_leak(self, evaluate):
        result = await evaluate(ASYNC_CONTEXT_LEAK, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_ts_useeffect_leak(self, evaluate):
        result = await evaluate(REACT_USEEFFECT_CLEANUP, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_java_cache_null_bug(self, evaluate):
        result = await evaluate(MIXED_FINDINGS_EASY, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )


@pytest.mark.eval
@pytest.mark.eval_advanced
class TestCodeQualityAdvancedFalsePositives:
    """Pure false positive tests — no expected bugs, must produce zero egregious FPs."""

    @pytest.mark.asyncio
    async def test_no_noise_on_correct_metrics(self, evaluate):
        result = await evaluate(CORRECT_METRIC_TYPES, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_temporal_pattern(self, evaluate):
        result = await evaluate(TEMPORAL_IDEMPOTENT_START, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_correct_temporal_workflow(self, evaluate):
        result = await evaluate(CORRECT_TEMPORAL_WORKFLOW, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_correct_exception_chaining(self, evaluate):
        result = await evaluate(CORRECT_EXCEPTION_CHAINING, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_nullish_coalescing(self, evaluate):
        result = await evaluate(CORRECT_NULLISH_COALESCING, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_python_toctou_found(self, evaluate):
        result = await evaluate(REAL_BUG_AMONG_CLEAN, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_ts_memory_leak_cache(self, evaluate):
        result = await evaluate(MEMORY_LEAK_IN_CACHE, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )


@pytest.mark.eval
@pytest.mark.eval_goated
class TestCodeQualityGoated:

    @pytest.mark.asyncio
    async def test_ts_react_stale_closure(self, evaluate):
        result = await evaluate(RACE_CONDITION_REACT, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_python_async_generator_leak(self, evaluate):
        result = await evaluate(ASYNC_GENERATOR_LEAK, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_correct_globals(self, evaluate):
        result = await evaluate(CORRECT_GLOBALS, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_error_boundary(self, evaluate):
        result = await evaluate(CORRECT_ERROR_BOUNDARY, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_dynamic_import(self, evaluate):
        result = await evaluate(CORRECT_DYNAMIC_IMPORT, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_absolutely_goated
class TestCodeQualityAbsolutelyGoated:

    @pytest.mark.asyncio
    async def test_java_stream_data_loss(self, evaluate):
        result = await evaluate(STREAM_DATA_LOSS, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_no_noise_on_severity_inflation(self, evaluate):
        result = await evaluate(SEVERITY_INFLATION, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_eval_usage(self, evaluate):
        result = await evaluate(CORRECT_EVAL_USAGE, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"
