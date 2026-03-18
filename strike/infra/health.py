"""GitHub webhook handler + legacy health-check server."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from pathlib import PurePosixPath

from fastapi import Request
from fastapi.responses import JSONResponse

log = logging.getLogger("strike.health")


async def handle_github_webhook(request: Request) -> JSONResponse:
    """Handle GitHub workflow_run webhook events for staging deployments.

    Works with FastAPI Request objects. Dependencies are read from
    ``request.app.state.webhook_deps``.
    """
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

    # ── Filter for workflow_run events ─────────────────────────────
    event = request.headers.get("X-GitHub-Event", "")
    if event != "workflow_run":
        return JSONResponse({"status": "ignored", "reason": "not workflow_run"})

    action = payload.get("action", "")
    conclusion = payload.get("workflow_run", {}).get("conclusion", "")
    if action != "completed" or conclusion != "success":
        return JSONResponse({"status": "ignored", "reason": "not successful completion"})

    # ── Extract workflow info ─────────────────────────────────────
    workflow_run = payload["workflow_run"]
    workflow_path = workflow_run.get("path", "")
    workflow_filename = PurePosixPath(workflow_path).name
    repo_full_name = payload.get("repository", {}).get("full_name", "")
    run_id = workflow_run.get("id")

    log.info(
        "Received workflow_run event: repo=%s workflow=%s run_id=%s",
        repo_full_name,
        workflow_filename,
        run_id,
    )

    # ── Match against repos.yaml config ───────────────────────────
    config = deps.get("config")
    github_client = deps.get("github_client")
    release_notes_generator = deps.get("release_notes_generator")

    if not config or not github_client or not release_notes_generator:
        log.warning("Release notes dependencies not configured — ignoring webhook")
        return JSONResponse({"status": "ignored", "reason": "not configured"})

    match = _match_workflow(config.repos, repo_full_name, workflow_filename, github_client)
    if not match:
        return JSONResponse({"status": "ignored", "reason": "no matching staging workflow"})

    repo_name, app_name = match

    # ── Extract release tag from head_branch ─────────────────────
    release_tag = workflow_run.get("head_branch", "")
    if not release_tag or release_tag == "main":
        log.info("Skipping release notes: head_branch='%s' for run %d", release_tag, run_id)
        return JSONResponse(
            {"status": "ignored", "reason": "no valid release tag in head_branch"}
        )

    log.info("Triggering release notes: repo=%s app=%s tag=%s", repo_name, app_name, release_tag)

    # ── Fire-and-forget background task ───────────────────────────
    asyncio.create_task(
        _generate_release_notes_bg(release_notes_generator, repo_name, release_tag, app_name),
    )

    return JSONResponse({"status": "accepted", "repo": repo_name, "tag": release_tag})


def _match_workflow(repos, repo_full_name, workflow_filename, github_client):
    """Match a webhook's workflow to a repo + optional app from config."""
    friendly_name = github_client.resolve_by_slug(repo_full_name)
    if not friendly_name:
        return None

    for repo in repos:
        if repo.name != friendly_name:
            continue
        cl = repo.changelog
        if not cl or not cl.enabled:
            continue

        if cl.staging_workflow and cl.staging_workflow == workflow_filename:
            return (repo.name, None)

        for app in cl.apps:
            if app.staging_workflow == workflow_filename:
                return (repo.name, app.name)

    return None


async def _generate_release_notes_bg(generator, repo_name, tag, app_name):
    """Background wrapper that catches all exceptions."""
    try:
        result = await generator.generate_for_deploy(repo_name, tag, app_name)
        log.info("Release notes result for %s %s: %s", app_name or repo_name, tag, result[:200])
    except Exception:
        log.exception("Release notes generation failed for %s %s", app_name or repo_name, tag)
