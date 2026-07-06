"""JWT authentication middleware for all /api/v1/* routes.

Uses a pure ASGI middleware instead of BaseHTTPMiddleware to avoid
CancelledError propagation into the SQLAlchemy connection pool when
clients disconnect (e.g. SSE streams).
"""

from __future__ import annotations

import json

import structlog
from jose import JWTError
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from open_agent_tag.api.auth.jwt_validator import JWTValidator

log = structlog.get_logger("open_agent_tag.api.middleware.auth")


class JWTAuthMiddleware:
    """Validates JWT Bearer tokens on every /api/v1/* request.

    Skips validation for:
    - Paths that do NOT start with /api/v1/
    - OPTIONS requests (CORS preflight)

    On success: stores verified claims on ``request.state.jwt_claims``.
    On failure: returns 401 JSON immediately, before the route handler runs.
    """

    def __init__(self, app: ASGIApp, jwt_validator: JWTValidator) -> None:
        self.app = app
        self.jwt_validator = jwt_validator

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        method: str = scope.get("method", "")

        # Pass through anything outside the API prefix
        if not path.startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return

        # Pass through CORS preflight
        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        # If claims are already set (e.g. by a test middleware), skip JWT validation
        request = Request(scope)
        if getattr(request.state, "jwt_claims", None):
            await self.app(scope, receive, send)
            return

        # Extract Authorization header
        headers = dict(scope.get("headers", []))
        auth_header = headers.get(b"authorization", b"").decode()

        if not auth_header.startswith("Bearer "):
            await self._send_401(send, "Missing or invalid Authorization header")
            return

        token = auth_header[len("Bearer "):]

        # Validate JWT
        try:
            claims = await self.jwt_validator.validate(token)
        except JWTError as exc:
            log.warning("auth.jwt_invalid", error=str(exc))
            await self._send_401(send, f"Invalid token: {exc}")
            return
        except KeyError as exc:
            log.warning("auth.jwks_key_not_found", error=str(exc))
            await self._send_401(send, "Token validation failed: unknown key ID")
            return
        except Exception:
            log.exception("auth.validation_error")
            await self._send_401(send, "Token validation failed")
            return

        # Attach verified claims to request state for downstream dependencies
        request.state.jwt_claims = claims

        await self.app(scope, receive, send)

    @staticmethod
    async def _send_401(send: Send, detail: str) -> None:
        body = json.dumps({"detail": detail}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    [b"content-type", b"application/json"],
                    [b"content-length", str(len(body)).encode()],
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
