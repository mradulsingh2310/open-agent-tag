"""Background daemon that destroys idle builder containers.

Runs as a separate thread in the strike process, checking every 60 seconds
for builder containers that have been idle for more than 5 minutes.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import threading
import time

log = logging.getLogger("strike.builders.cleanup")

BUILDER_CONTAINERS = ["zeus-builder", "ui-builder", "iris-builder", "proto-builder"]
IDLE_TTL_SECONDS = int(os.getenv("BUILDER_IDLE_TTL", "300"))
CHECK_INTERVAL_SECONDS = int(os.getenv("BUILDER_CLEANUP_INTERVAL", "60"))


def _get_last_used(container: str) -> float | None:
    """Get last-used timestamp from container's /tmp/.last-used file."""
    try:
        result = subprocess.run(
            ["docker", "exec", container, "cat", "/tmp/.last-used"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            return float(result.stdout.strip())
        return None
    except Exception:
        return None


def _get_process_count(container: str) -> int:
    """Get number of running processes in container (excluding header line)."""
    try:
        result = subprocess.run(
            ["docker", "top", container],
            capture_output=True,
            text=True,
            timeout=5,
        )
        lines = result.stdout.strip().split("\n")
        return max(0, len(lines) - 1)
    except Exception:
        return 0


def _container_running(container: str) -> bool:
    """Check if container exists and is running."""
    result = subprocess.run(
        [
            "docker",
            "ps",
            "--filter",
            f"name={container}",
            "--filter",
            "status=running",
            "-q",
        ],
        capture_output=True,
        text=True,
    )
    return bool(result.stdout.strip())


def _destroy_container(container: str) -> bool:
    """Destroy a container forcefully."""
    try:
        subprocess.run(
            ["docker", "rm", "-f", container],
            check=True,
            timeout=10,
        )
        log.info("Destroyed idle container: %s", container)
        return True
    except Exception as e:
        log.warning("Failed to destroy %s: %s", container, e)
        return False


async def _cleanup_loop() -> None:
    """Main cleanup loop - runs forever."""
    while True:
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)

        now = time.time()

        for container in BUILDER_CONTAINERS:
            if not _container_running(container):
                continue

            last_used = _get_last_used(container)
            if last_used is None:
                continue

            idle_time = now - last_used

            if idle_time > IDLE_TTL_SECONDS:
                proc_count = _get_process_count(container)
                if proc_count <= 1:
                    _destroy_container(container)


def start_cleanup_daemon() -> None:
    """Start the cleanup daemon in a background thread."""

    def _run_loop() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_cleanup_loop())
        except Exception:
            log.exception("Builder cleanup daemon crashed")

    thread = threading.Thread(target=_run_loop, daemon=True, name="builder-cleanup")
    thread.start()
    log.info(
        "Builder cleanup daemon started (TTL=%ds, interval=%ds)",
        IDLE_TTL_SECONDS,
        CHECK_INTERVAL_SECONDS,
    )
