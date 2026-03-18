"""JWT authentication middleware for all /api/v1/* routes."""

from __future__ import annotations

import structlog
from fastapi import Request, Response
from fastapi.responses import JSONResponse
from jose import JWTError
from starlette.middleware.base import BaseHTTPMiddleware

from strike.api.auth.jwt_validator import JWTValidator

log = structlog.get_logger("strike.api.middleware.auth")


class JWTAuthMiddleware(BaseHTTPMiddleware):
    """Validates JWT Bearer tokens on every /api/v1/* request.

    Skips validation for:
    - Paths that do NOT start with /api/v1/
    - OPTIONS requests (CORS preflight)

    On success: stores verified claims on ``request.state.jwt_claims``.
    On failure: returns 401 JSON immediately, before the route handler runs.
    """

    def __init__(self, app, jwt_validator: JWTValidator) -> None:
        super().__init__(app)
        self.jwt_validator = jwt_validator

    async def dispatch(self, request: Request, call_next) -> Response:
        # Pass through anything outside the API prefix
        if not request.url.path.startswith("/strike/api/v1/"):
            return await call_next(request)

        # Pass through CORS preflight — the CORSMiddleware (outermost) handles it,
        # but we double-guard here in case middleware ordering shifts.
        if request.method == "OPTIONS":
            return await call_next(request)

        # If claims are already set (e.g. by a test middleware), skip JWT validation
        if getattr(request.state, "jwt_claims", None):
            return await call_next(request)

        # Require Authorization: Bearer <token>
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return JSONResponse(
                status_code=401,
                content={"detail": "Missing or invalid Authorization header"},
            )

        token = auth_header[len("Bearer "):]

        # Validate JWT
        try:
            claims = await self.jwt_validator.validate(token)
        except JWTError as exc:
            log.warning("auth.jwt_invalid", error=str(exc))
            return JSONResponse(
                status_code=401,
                content={"detail": f"Invalid token: {exc}"},
            )
        except KeyError as exc:
            log.warning("auth.jwks_key_not_found", error=str(exc))
            return JSONResponse(
                status_code=401,
                content={"detail": "Token validation failed: unknown key ID"},
            )
        except Exception:
            log.exception("auth.validation_error")
            return JSONResponse(
                status_code=401,
                content={"detail": "Token validation failed"},
            )

        # Attach verified claims to request state for downstream dependencies
        request.state.jwt_claims = claims

        return await call_next(request)
