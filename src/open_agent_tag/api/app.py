"""FastAPI application factory for the Open Agent Tag API."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import structlog
import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from open_agent_tag.api.auth.jwks import JWKSCache
from open_agent_tag.api.auth.jwt_validator import JWTValidator
from open_agent_tag.api.middleware.auth import JWTAuthMiddleware
from open_agent_tag.common.config.settings import open_agent_tag_settings
from open_agent_tag.infra.health import handle_github_webhook

if TYPE_CHECKING:
    from open_agent_tag.services.app_services import AppServices

log = structlog.get_logger("open_agent_tag.api.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan — startup and shutdown hooks."""
    log.info("api.startup", host=open_agent_tag_settings.api_host, port=open_agent_tag_settings.api_port)
    yield
    # Clean up JWKS HTTP client on shutdown
    jwks_cache: JWKSCache | None = getattr(app.state, "jwks_cache", None)
    if jwks_cache is not None:
        await jwks_cache.close()
    log.info("api.shutdown")


def create_app(services: AppServices) -> FastAPI:
    """Create the FastAPI application.

    Middleware order (outermost → innermost):
    1. CORSMiddleware  — handles preflight before auth sees the request
    2. JWTAuthMiddleware — validates Bearer token on /api/v1/* routes

    Args:
        services: Shared application services (created in main.py).
    """
    app = FastAPI(
        title="Open Agent Tag API",
        version="0.1.0",
        lifespan=lifespan,
    )

    # Store services on app.state for access in dependencies/routes
    app.state.services = services

    # ── CORS (outermost — must handle preflight before auth) ──────────
    # allow_origin_regex covers all localhost/127.0.0.1 variants on any port.
    # allow_origins picks up any extra origins from CORS_ALLOWED_ORIGINS env
    # var (e.g. ngrok tunnels). Both lists are checked by CORSMiddleware.
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
        allow_origins=open_agent_tag_settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── JWT Auth middleware ───────────────────────────────────────────
    jwks_cache = JWKSCache(
        jwks_url=open_agent_tag_settings.jumpcloud_jwks_url,
        ttl_seconds=3600,
    )
    jwt_validator = JWTValidator(
        jwks_cache=jwks_cache,
        issuer=open_agent_tag_settings.jumpcloud_issuer,
        audience=open_agent_tag_settings.jumpcloud_audience,
    )
    app.add_middleware(JWTAuthMiddleware, jwt_validator=jwt_validator)

    # Keep reference for cleanup in lifespan
    app.state.jwks_cache = jwks_cache

    # ── Routes ────────────────────────────────────────────────────────
    from open_agent_tag.api.routes import router

    app.include_router(router, prefix="/api/v1")

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.post("/webhook/github")
    async def github_webhook(request: Request):
        return await handle_github_webhook(request)

    return app


async def start_api_server(services: AppServices, **webhook_deps) -> None:
    """Start the Open Agent Tag API server as an async task.

    Args:
        services: Shared application services.
        **webhook_deps: Dependencies for the GitHub webhook handler
            (webhook_secret, release_notes_generator, github_client, config, etc.)
    """
    app = create_app(services)
    # Store webhook dependencies on app.state for the webhook handler
    webhook_deps["services"] = services
    app.state.webhook_deps = webhook_deps
    config = uvicorn.Config(
        app,
        host=open_agent_tag_settings.api_host,
        port=open_agent_tag_settings.api_port,
        log_level="info",
    )
    server = uvicorn.Server(config)
    await server.serve()
