"""FastAPI application factory for the Strike API."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import structlog
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from strike.common.config.settings import strike_settings

if TYPE_CHECKING:
    from strike.services.app_services import AppServices

log = structlog.get_logger("strike.api.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan — startup and shutdown hooks."""
    log.info("api.startup", host=strike_settings.api_host, port=strike_settings.api_port)
    yield
    log.info("api.shutdown")


def create_app(services: AppServices) -> FastAPI:
    """Create the FastAPI application.

    Args:
        services: Shared application services (created in main.py).
    """
    app = FastAPI(
        title="Strike API",
        version="0.1.0",
        lifespan=lifespan,
    )

    # Store services on app.state for access in dependencies/routes
    app.state.services = services

    # CORS for frontend dev servers
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",  # Next.js dev
            "http://localhost:5173",  # Vite/Electron dev
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Mount routes
    from strike.api.routes import router

    app.include_router(router, prefix="/api/v1")

    return app


async def start_api_server(services: AppServices) -> None:
    """Start the Strike API server as an async task.

    Same pattern as the embedded proxy: uvicorn.Config + uvicorn.Server.
    """
    app = create_app(services)
    config = uvicorn.Config(
        app,
        host=strike_settings.api_host,
        port=strike_settings.api_port,
        log_level="info",
    )
    server = uvicorn.Server(config)
    await server.serve()
