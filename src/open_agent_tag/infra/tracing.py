"""MLflow tracing setup for Databricks.

Sends LLM traces to Databricks MLflow Tracking for observability.
Runs alongside OpenTelemetry metrics (no conflicts).

Authentication: OAuth M2M via service principal
    DATABRICKS_HOST: Databricks workspace URL
    DATABRICKS_CLIENT_ID: Service principal client ID
    DATABRICKS_CLIENT_SECRET: Service principal OAuth secret
"""

from __future__ import annotations

import logging
import os

_mlflow_enabled = False
log = logging.getLogger("open_agent_tag.tracing")


def setup_mlflow_tracing() -> bool:
    """Initialize MLflow tracing to Databricks.

    Requires:
        DATABRICKS_HOST: Databricks workspace URL
        DATABRICKS_CLIENT_ID: Service principal client ID
        DATABRICKS_CLIENT_SECRET: Service principal OAuth secret

    Returns:
        True if MLflow tracing was enabled, False otherwise.
    """
    global _mlflow_enabled

    host = os.getenv("DATABRICKS_HOST")
    client_id = os.getenv("DATABRICKS_CLIENT_ID")
    client_secret = os.getenv("DATABRICKS_CLIENT_SECRET")

    if not host or not client_id or not client_secret:
        log.info(
            "MLflow tracing disabled (missing DATABRICKS_HOST, "
            "DATABRICKS_CLIENT_ID, or DATABRICKS_CLIENT_SECRET)"
        )
        return False

    try:
        import mlflow

        mlflow.set_tracking_uri("databricks")
        mlflow.set_experiment("/Shared/open-agent-tag-agent")

        mlflow.anthropic.autolog()

        _mlflow_enabled = True
        log.info(
            "MLflow tracing enabled -> %s (experiment: /Shared/open-agent-tag-agent)",
            host,
        )
        return True

    except ImportError as e:
        log.warning("MLflow not installed, tracing disabled: %s", e)
        return False
    except Exception as e:
        log.error("Failed to initialize MLflow tracing: %s", e)
        return False


def is_mlflow_enabled() -> bool:
    """Check if MLflow tracing is currently enabled."""
    return _mlflow_enabled
