"""Lightweight HTTP health-check server for container orchestration."""

from __future__ import annotations

import logging

from aiohttp import web

log = logging.getLogger("strike.health")

HEALTH_PORT = 8080


async def _health(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def start_health_server() -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/health", _health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", HEALTH_PORT)
    await site.start()
    log.info("Health server listening on :%s", HEALTH_PORT)
    return runner
