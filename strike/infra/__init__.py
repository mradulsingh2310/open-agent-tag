"""Infrastructure components (telemetry, health checks, etc.)."""

from strike.infra.health import start_health_server
from strike.infra.telemetry import get_instruments, setup_otel

__all__ = ["get_instruments", "setup_otel", "start_health_server"]
