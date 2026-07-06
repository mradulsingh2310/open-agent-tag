"""OpenTelemetry logging + metrics setup for Open Agent Tag.

Conditional on OTLP_COLLECTOR_URL env var AND ENVIRONMENT != "local".
When disabled, all get_instruments() values are None so callers can
simply guard with ``if instruments["query_count"]: ...``
"""

from __future__ import annotations

import logging
import os
from typing import Any

_otel_enabled = False
_meter = None
_instruments: dict[str, Any] | None = None


def setup_otel() -> logging.Logger:
    """Initialise OTel logging + metrics providers and return root logger.

    Always configures console logging.  OTel export is only added when
    ``OTLP_COLLECTOR_URL`` is set and ``ENVIRONMENT`` is not ``"local"``.
    """
    global _otel_enabled, _meter  # noqa: PLW0603

    # Console logging — always active
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    logger = logging.getLogger("open_agent_tag")

    collector_url = os.getenv("OTLP_COLLECTOR_URL")
    environment = os.getenv("ENVIRONMENT", "local")

    if not collector_url or environment == "local":
        logger.info("OTel export disabled (ENVIRONMENT=%s)", environment)
        return logger

    # --- OTel imports (only when enabled) ---
    from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import (
        OTLPMetricExporter,
    )
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource

    resource = Resource.create({"service.name": "open-agent-tag", "deployment.environment": environment})

    # Logging provider
    log_exporter = OTLPLogExporter(endpoint=collector_url, insecure=True)
    log_provider = LoggerProvider(resource=resource)
    log_provider.add_log_record_processor(
        BatchLogRecordProcessor(log_exporter, schedule_delay_millis=5000)
    )
    handler = LoggingHandler(level=logging.INFO, logger_provider=log_provider)
    logging.getLogger().addHandler(handler)

    # Metrics provider
    metric_exporter = OTLPMetricExporter(endpoint=collector_url, insecure=True)
    reader = PeriodicExportingMetricReader(metric_exporter, export_interval_millis=30_000)
    meter_provider = MeterProvider(resource=resource, metric_readers=[reader])
    _meter = meter_provider.get_meter("open_agent_tag.agent", version="1.0.0")

    _otel_enabled = True
    logger.info("OTel export enabled → %s", collector_url)
    return logger


def get_instruments() -> dict[str, Any]:
    """Return dict of metric instruments (created lazily, cached)."""
    global _instruments  # noqa: PLW0603

    if _instruments is not None:
        return _instruments

    if not _otel_enabled or _meter is None:
        _instruments = {
            "query_count": None,
            "query_errors": None,
            "agent_duration": None,
            "agent_rounds": None,
            "tokens_input": None,
            "tokens_output": None,
            "cost_input": None,
            "cost_output": None,
            "cost_total": None,
            "tool_calls": None,
            "tool_duration": None,
        }
        return _instruments

    _instruments = {
        "query_count": _meter.create_counter(
            "open_agent_tag.query.count", description="Total queries handled"
        ),
        "query_errors": _meter.create_counter(
            "open_agent_tag.query.errors", description="Queries that errored"
        ),
        "agent_duration": _meter.create_histogram(
            "open_agent_tag.agent.duration_ms",
            description="End-to-end agent loop time in ms",
            unit="ms",
        ),
        "agent_rounds": _meter.create_histogram(
            "open_agent_tag.agent.rounds",
            description="Number of tool rounds per query",
        ),
        "tokens_input": _meter.create_counter(
            "open_agent_tag.agent.tokens_input",
            description="Anthropic input tokens consumed",
        ),
        "tokens_output": _meter.create_counter(
            "open_agent_tag.agent.tokens_output",
            description="Anthropic output tokens consumed",
        ),
        "cost_input": _meter.create_counter(
            "open_agent_tag.agent.cost_input_usd",
            description="Cost of input tokens in USD",
            unit="usd",
        ),
        "cost_output": _meter.create_counter(
            "open_agent_tag.agent.cost_output_usd",
            description="Cost of output tokens in USD",
            unit="usd",
        ),
        "cost_total": _meter.create_counter(
            "open_agent_tag.agent.cost_total_usd",
            description="Total cost (input + output) in USD per query",
            unit="usd",
        ),
        "tool_calls": _meter.create_counter(
            "open_agent_tag.tool.calls",
            description="Tool invocations by tool name",
        ),
        "tool_duration": _meter.create_histogram(
            "open_agent_tag.tool.duration_ms",
            description="Per-tool execution time in ms",
            unit="ms",
        ),
    }
    return _instruments
