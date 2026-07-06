"""Infrastructure components (telemetry, health checks, etc.)."""

from open_agent_tag.infra.telemetry import get_instruments, setup_otel

__all__ = ["get_instruments", "setup_otel"]
