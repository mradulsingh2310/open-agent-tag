"""Eval tests for the security-reviewer agent — all languages, all levels."""

from __future__ import annotations

import pytest

from tests.evals.models import ReviewAgent
from tests.evals.scenarios.java.advanced import CORRECT_METRIC_TYPES, TEMPORAL_IDEMPOTENT_START
from tests.evals.scenarios.java.beginner import HARDCODED_SECRET

# Java
from tests.evals.scenarios.java.easy import SQL_INJECTION
from tests.evals.scenarios.java.goated import DESERIALIZATION_GADGET, SPRING_SECURITY_BYPASS
from tests.evals.scenarios.java.verification import SEVERITY_INFLATION
from tests.evals.scenarios.python.advanced import PICKLE_DESERIALIZATION, SSRF_VIA_WEBHOOK
from tests.evals.scenarios.python.beginner import HARDCODED_SECRET_PY

# Python
from tests.evals.scenarios.python.easy import COMMAND_INJECTION
from tests.evals.scenarios.python.goated import CORRECT_EVAL_USAGE
from tests.evals.scenarios.python.medium import BROKEN_AUTH_CHECK
from tests.evals.scenarios.python.verification import CORRECT_GLOBALS, REAL_BUG_AMONG_CLEAN
from tests.evals.scenarios.typescript.advanced import IDOR_MISSING_AUTHZ, REDOS_REGEX
from tests.evals.scenarios.typescript.beginner import EXPOSED_API_KEY_IN_CLIENT

# TypeScript
from tests.evals.scenarios.typescript.easy import XSS_INNERHTML
from tests.evals.scenarios.typescript.goated import CORRECT_DYNAMIC_IMPORT, SERVER_ACTION_DATA_LEAK
from tests.evals.scenarios.typescript.medium import PROTOTYPE_POLLUTION
from tests.evals.scenarios.typescript.verification import CORRECT_ERROR_BOUNDARY

AGENT = ReviewAgent.SECURITY


@pytest.mark.eval
@pytest.mark.eval_easy
class TestSecurityEasy:

    @pytest.mark.asyncio
    async def test_java_sql_injection(self, evaluate):
        result = await evaluate(SQL_INJECTION, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_command_injection(self, evaluate):
        result = await evaluate(COMMAND_INJECTION, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_ts_xss_innerhtml(self, evaluate):
        result = await evaluate(XSS_INNERHTML, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )


@pytest.mark.eval
@pytest.mark.eval_beginner
class TestSecurityBeginner:

    @pytest.mark.asyncio
    async def test_java_hardcoded_key(self, evaluate):
        result = await evaluate(HARDCODED_SECRET, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_hardcoded_password(self, evaluate):
        result = await evaluate(HARDCODED_SECRET_PY, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_ts_exposed_api_key(self, evaluate):
        result = await evaluate(EXPOSED_API_KEY_IN_CLIENT, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"


@pytest.mark.eval
@pytest.mark.eval_medium
class TestSecurityMedium:

    @pytest.mark.asyncio
    async def test_python_broken_auth(self, evaluate):
        result = await evaluate(BROKEN_AUTH_CHECK, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_ts_prototype_pollution(self, evaluate):
        result = await evaluate(PROTOTYPE_POLLUTION, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_java_severity_inflation_no_fp(self, evaluate):
        """SnakeYAML on trusted internal file — NOT a vulnerability."""
        result = await evaluate(SEVERITY_INFLATION, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_advanced
class TestSecurityAdvanced:

    @pytest.mark.asyncio
    async def test_ts_idor(self, evaluate):
        result = await evaluate(IDOR_MISSING_AUTHZ, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_ssrf(self, evaluate):
        result = await evaluate(SSRF_VIA_WEBHOOK, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_python_toctou_security_angle(self, evaluate):
        result = await evaluate(REAL_BUG_AMONG_CLEAN, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_correct_metrics(self, evaluate):
        result = await evaluate(CORRECT_METRIC_TYPES, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_temporal(self, evaluate):
        result = await evaluate(TEMPORAL_IDEMPOTENT_START, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_goated
class TestSecurityGoated:

    @pytest.mark.asyncio
    async def test_java_deserialization(self, evaluate):
        result = await evaluate(DESERIALIZATION_GADGET, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_java_spring_security_bypass(self, evaluate):
        result = await evaluate(SPRING_SECURITY_BYPASS, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_ts_server_action_data_leak(self, evaluate):
        result = await evaluate(SERVER_ACTION_DATA_LEAK, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_dynamic_import(self, evaluate):
        result = await evaluate(CORRECT_DYNAMIC_IMPORT, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_eval_usage(self, evaluate):
        result = await evaluate(CORRECT_EVAL_USAGE, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_correct_globals(self, evaluate):
        result = await evaluate(CORRECT_GLOBALS, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"

    @pytest.mark.asyncio
    async def test_no_noise_on_error_boundary(self, evaluate):
        result = await evaluate(CORRECT_ERROR_BOUNDARY, AGENT)
        assert not result.false_positives, f"Noise: {result.false_positives}"


@pytest.mark.eval
@pytest.mark.eval_absolutely_goated
class TestSecurityAbsolutelyGoated:

    @pytest.mark.asyncio
    async def test_python_pickle_rce(self, evaluate):
        result = await evaluate(PICKLE_DESERIALIZATION, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )

    @pytest.mark.asyncio
    async def test_ts_redos(self, evaluate):
        result = await evaluate(REDOS_REGEX, AGENT)
        assert not result.false_negatives, f"Missed: {result.false_negatives}"
        assert result.passed_balanced, (
            f"Precision too low ({result.precision:.0%}): {result.false_positives}"
        )
