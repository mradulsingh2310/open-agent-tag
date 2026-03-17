"""HTTP server: health-check + GitHub webhook for release notes."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from pathlib import PurePosixPath

from aiohttp import web

log = logging.getLogger("strike.health")

PORT = 8080


async def _health(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def _github_webhook(request: web.Request) -> web.Response:
    """Handle GitHub workflow_run webhook events for staging deployments."""
    app = request.app

    # ── Read body & verify HMAC signature ─────────────────────────
    body = await request.read()
    if not body:
        return web.json_response({"error": "empty body"}, status=400)

    webhook_secret: str = app.get("webhook_secret", "")
    if webhook_secret:
        signature = request.headers.get("X-Hub-Signature-256", "")
        if not signature:
            return web.json_response({"error": "missing signature"}, status=401)
        expected = (
            "sha256="
            + hmac.new(
                webhook_secret.encode(),
                body,
                hashlib.sha256,
            ).hexdigest()
        )
        if not hmac.compare_digest(signature, expected):
            return web.json_response({"error": "invalid signature"}, status=401)

    # Support both application/json and x-www-form-urlencoded
    content_type = request.content_type or ""
    if "form-urlencoded" in content_type:
        from urllib.parse import parse_qs

        form = parse_qs(body.decode())
        raw = form.get("payload", [b""])[0]
        if not raw:
            return web.json_response({"error": "missing payload field"}, status=400)
        payload = json.loads(raw)
    else:
        payload = json.loads(body)

    # ── Filter for workflow_run events ─────────────────────────────
    event = request.headers.get("X-GitHub-Event", "")
    if event != "workflow_run":
        return web.json_response({"status": "ignored", "reason": "not workflow_run"})

    action = payload.get("action", "")
    conclusion = payload.get("workflow_run", {}).get("conclusion", "")
    if action != "completed" or conclusion != "success":
        return web.json_response({"status": "ignored", "reason": "not successful completion"})

    # ── Extract workflow info ─────────────────────────────────────
    workflow_run = payload["workflow_run"]
    workflow_path = workflow_run.get("path", "")  # e.g. .github/workflows/promote-staging.yml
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
    config = app.get("config")
    github_client = app.get("github_client")
    release_notes_generator = app.get("release_notes_generator")

    if not config or not github_client or not release_notes_generator:
        log.warning("Release notes dependencies not configured — ignoring webhook")
        return web.json_response({"status": "ignored", "reason": "not configured"})

    match = _match_workflow(config.repos, repo_full_name, workflow_filename, github_client)
    if not match:
        return web.json_response({"status": "ignored", "reason": "no matching staging workflow"})

    repo_name, app_name = match

    # ── Extract release tag from head_branch ─────────────────────
    # GitHub doesn't expose workflow_dispatch inputs in the webhook
    # payload or REST API. The workflow must be triggered from a tag
    # ref so that head_branch contains the tag name.
    release_tag = workflow_run.get("head_branch", "")
    if not release_tag or release_tag == "main":
        log.info("Skipping release notes: head_branch='%s' for run %d", release_tag, run_id)
        return web.json_response(
            {"status": "ignored", "reason": "no valid release tag in head_branch"}
        )

    log.info("Triggering release notes: repo=%s app=%s tag=%s", repo_name, app_name, release_tag)

    # ── Fire-and-forget background task ───────────────────────────
    asyncio.create_task(
        _generate_release_notes_bg(release_notes_generator, repo_name, release_tag, app_name),
    )

    return web.json_response({"status": "accepted", "repo": repo_name, "tag": release_tag})


def _match_workflow(repos, repo_full_name, workflow_filename, github_client):
    """Match a webhook's workflow to a repo + optional app from config.

    Returns (repo_name, app_name | None) or None if no match.
    """
    # Resolve GitHub slug to friendly name
    friendly_name = github_client.resolve_by_slug(repo_full_name)
    if not friendly_name:
        return None

    for repo in repos:
        if repo.name != friendly_name:
            continue
        cl = repo.changelog
        if not cl or not cl.enabled:
            continue

        # Check direct staging_workflow (non-monorepo)
        if cl.staging_workflow and cl.staging_workflow == workflow_filename:
            return (repo.name, None)

        # Check app-level workflows (monorepo)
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


async def start_health_server(
    *,
    webhook_secret: str = "",
    release_notes_generator=None,
    github_client=None,
    config=None,
    bot_username: str = "",
    review_session_manager=None,
    worktree_manager=None,
    git_ops=None,
    mcp_server=None,
    repo_manager=None,
) -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/strike/health", _health)
    app.router.add_post("/strike/webhook/github", _github_webhook)

    # Store dependencies for webhook handler access
    app["webhook_secret"] = webhook_secret
    app["release_notes_generator"] = release_notes_generator
    app["github_client"] = github_client
    app["config"] = config
    app["bot_username"] = bot_username
    app["review_session_manager"] = review_session_manager
    app["worktree_manager"] = worktree_manager
    app["git_ops"] = git_ops
    app["mcp_server"] = mcp_server
    app["repo_manager"] = repo_manager

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    return runner
