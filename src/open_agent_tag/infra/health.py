"""GitHub webhook dispatcher — routes events to per-type handlers."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging

from fastapi import Request
from fastapi.responses import JSONResponse

from open_agent_tag.infra.webhook_handlers import (
    handle_issue_comment,
    handle_pr_review_comment,
    handle_pull_request,
    handle_push,
    handle_workflow_run,
)

log = logging.getLogger("open_agent_tag.health")

# Map GitHub event types to handler functions.
# Each handler has signature: (payload: dict, deps: dict) -> dict
_EVENT_HANDLERS = {
    "workflow_run": handle_workflow_run,
    "pull_request": handle_pull_request,
    "pull_request_review_comment": handle_pr_review_comment,
    "issue_comment": handle_issue_comment,
    "push": handle_push,
}


async def handle_github_webhook(request: Request) -> JSONResponse:
    """Verify HMAC, parse payload, and dispatch to the appropriate event handler."""
    deps = getattr(request.app.state, "webhook_deps", {})

    # ── Read body & verify HMAC signature ─────────────────────────
    body = await request.body()
    if not body:
        return JSONResponse({"error": "empty body"}, status_code=400)

    webhook_secret: str = deps.get("webhook_secret", "")
    if webhook_secret:
        signature = request.headers.get("X-Hub-Signature-256", "")
        if not signature:
            return JSONResponse({"error": "missing signature"}, status_code=401)
        expected = (
            "sha256="
            + hmac.new(
                webhook_secret.encode(),
                body,
                hashlib.sha256,
            ).hexdigest()
        )
        if not hmac.compare_digest(signature, expected):
            return JSONResponse({"error": "invalid signature"}, status_code=401)

    # Support both application/json and x-www-form-urlencoded
    content_type = request.headers.get("content-type", "")
    if "form-urlencoded" in content_type:
        from urllib.parse import parse_qs

        form = parse_qs(body.decode())
        raw = form.get("payload", [b""])[0]
        if not raw:
            return JSONResponse({"error": "missing payload field"}, status_code=400)
        payload = json.loads(raw)
    else:
        payload = json.loads(body)

    # ── Dispatch to event handler ─────────────────────────────────
    event = request.headers.get("X-GitHub-Event", "")
    handler = _EVENT_HANDLERS.get(event)
    if not handler:
        return JSONResponse({"status": "ignored", "reason": f"unhandled event: {event}"})

    result = await handler(payload, deps)
    return JSONResponse(result)
