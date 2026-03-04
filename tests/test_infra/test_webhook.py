"""Tests for GitHub webhook handler in strike.health."""

from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from aiohttp import web

from strike.infra.health import _match_workflow
from strike.common.config import ChangelogAppConfig, ChangelogConfig, RepoConfig


# ── _match_workflow ────────────────────────────────────────────────────


def _make_repos() -> list[RepoConfig]:
    return [
        RepoConfig(
            name="Zeus",
            url="https://github.com/dealmeridian/zeus_backend.git",
            branch="main",
            description="",
            changelog=ChangelogConfig(
                enabled=True,
                staging_workflow="promote-staging.yml",
            ),
        ),
        RepoConfig(
            name="UI Monorepo",
            url="https://github.com/dealmeridian/apps-web.git",
            branch="main",
            description="",
            changelog=ChangelogConfig(
                enabled=True,
                apps=[
                    ChangelogAppConfig(
                        name="Athena", staging_workflow="athena-promote-staging.yaml"
                    ),
                    ChangelogAppConfig(
                        name="Apollo", staging_workflow="apollo-promote-staging.yaml"
                    ),
                ],
            ),
        ),
        RepoConfig(
            name="Proto models",
            url="https://github.com/dealmeridian/api.git",
            branch="main",
            description="",
            changelog=None,  # no changelog
        ),
    ]


def _make_github_client(slug_map: dict[str, str]) -> MagicMock:
    client = MagicMock()
    client.resolve_by_slug = lambda full_name: slug_map.get(full_name)
    return client


class TestMatchWorkflow:
    def test_matches_zeus_staging(self):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        result = _match_workflow(repos, "dealmeridian/zeus_backend", "promote-staging.yml", gh)
        assert result == ("Zeus", None)

    def test_matches_athena_app(self):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/apps-web": "UI Monorepo"})
        result = _match_workflow(repos, "dealmeridian/apps-web", "athena-promote-staging.yaml", gh)
        assert result == ("UI Monorepo", "Athena")

    def test_matches_apollo_app(self):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/apps-web": "UI Monorepo"})
        result = _match_workflow(repos, "dealmeridian/apps-web", "apollo-promote-staging.yaml", gh)
        assert result == ("UI Monorepo", "Apollo")

    def test_no_match_unknown_repo(self):
        repos = _make_repos()
        gh = _make_github_client({})
        result = _match_workflow(repos, "unknown/repo", "promote-staging.yml", gh)
        assert result is None

    def test_no_match_wrong_workflow(self):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        result = _match_workflow(repos, "dealmeridian/zeus_backend", "ci.yml", gh)
        assert result is None

    def test_no_match_changelog_disabled(self):
        repos = _make_repos()
        # Proto models has changelog=None
        gh = _make_github_client({"dealmeridian/api": "Proto models"})
        result = _match_workflow(repos, "dealmeridian/api", "promote-staging.yml", gh)
        assert result is None

    def test_no_match_monorepo_wrong_workflow(self):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/apps-web": "UI Monorepo"})
        result = _match_workflow(repos, "dealmeridian/apps-web", "promote-staging.yml", gh)
        assert result is None


# ── Webhook HTTP handler ───────────────────────────────────────────────


def _sign_payload(secret: str, payload: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


def _make_workflow_run_payload(
    *,
    action: str = "completed",
    conclusion: str = "success",
    workflow_path: str = ".github/workflows/promote-staging.yml",
    repo_full_name: str = "dealmeridian/zeus_backend",
    run_id: int = 12345,
    head_branch: str = "",
) -> dict:
    return {
        "action": action,
        "workflow_run": {
            "id": run_id,
            "path": workflow_path,
            "conclusion": conclusion,
            "head_branch": head_branch,
        },
        "repository": {
            "full_name": repo_full_name,
        },
    }


@pytest_asyncio.fixture
async def webhook_app():
    """Create a test aiohttp app with the webhook routes."""
    from strike.infra.health import _github_webhook, _health

    app = web.Application()
    app.router.add_get("/health", _health)
    app.router.add_post("/webhook/github", _github_webhook)

    # Default: no secret, no dependencies
    app["webhook_secret"] = ""
    app["release_notes_generator"] = None
    app["github_client"] = None
    app["config"] = None
    return app


@pytest_asyncio.fixture
async def client(webhook_app, aiohttp_client):
    return await aiohttp_client(webhook_app)


@pytest.mark.asyncio
class TestWebhookHandler:
    async def test_health_still_works(self, client):
        resp = await client.get("/health")
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "ok"

    async def test_non_workflow_run_event_ignored(self, client):
        payload = {"action": "completed"}
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={"X-GitHub-Event": "push"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "ignored"
        assert data["reason"] == "not workflow_run"

    async def test_failed_workflow_ignored(self, client):
        payload = _make_workflow_run_payload(conclusion="failure")
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={"X-GitHub-Event": "workflow_run"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["reason"] == "not successful completion"

    async def test_in_progress_action_ignored(self, client):
        payload = _make_workflow_run_payload(action="in_progress")
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={"X-GitHub-Event": "workflow_run"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["reason"] == "not successful completion"

    async def test_no_dependencies_configured_ignored(self, client):
        payload = _make_workflow_run_payload()
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={"X-GitHub-Event": "workflow_run"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["reason"] == "not configured"

    async def test_no_matching_workflow_ignored(self, webhook_app, aiohttp_client):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        config = MagicMock()
        config.repos = repos

        webhook_app["config"] = config
        webhook_app["github_client"] = gh
        webhook_app["release_notes_generator"] = MagicMock()

        client = await aiohttp_client(webhook_app)
        payload = _make_workflow_run_payload(workflow_path=".github/workflows/ci.yml")
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={"X-GitHub-Event": "workflow_run"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["reason"] == "no matching staging workflow"

    async def test_no_release_tag_ignored(self, webhook_app, aiohttp_client):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        config = MagicMock()
        config.repos = repos

        webhook_app["config"] = config
        webhook_app["github_client"] = gh
        webhook_app["release_notes_generator"] = MagicMock()

        client = await aiohttp_client(webhook_app)
        # head_branch="" → no valid release tag
        payload = _make_workflow_run_payload()
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={"X-GitHub-Event": "workflow_run"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["reason"] == "no valid release tag in head_branch"

    async def test_successful_trigger_returns_accepted(self, webhook_app, aiohttp_client):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        config = MagicMock()
        config.repos = repos
        generator = AsyncMock()

        webhook_app["config"] = config
        webhook_app["github_client"] = gh
        webhook_app["release_notes_generator"] = generator

        client = await aiohttp_client(webhook_app)
        payload = _make_workflow_run_payload(head_branch="v1.0.0-alpha.05")
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={"X-GitHub-Event": "workflow_run"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "accepted"
        assert data["repo"] == "Zeus"
        assert data["tag"] == "v1.0.0-alpha.05"

    async def test_monorepo_app_trigger(self, webhook_app, aiohttp_client):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/apps-web": "UI Monorepo"})
        config = MagicMock()
        config.repos = repos
        generator = AsyncMock()

        webhook_app["config"] = config
        webhook_app["github_client"] = gh
        webhook_app["release_notes_generator"] = generator

        client = await aiohttp_client(webhook_app)
        payload = _make_workflow_run_payload(
            workflow_path=".github/workflows/athena-promote-staging.yaml",
            repo_full_name="dealmeridian/apps-web",
            head_branch="v2.0.0",
        )
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={"X-GitHub-Event": "workflow_run"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "accepted"
        assert data["repo"] == "UI Monorepo"


# ── HMAC signature verification ────────────────────────────────────────


@pytest.mark.asyncio
class TestWebhookHMAC:
    async def test_missing_signature_returns_401(self, webhook_app, aiohttp_client):
        webhook_app["webhook_secret"] = "my-secret"
        client = await aiohttp_client(webhook_app)

        payload = _make_workflow_run_payload()
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={"X-GitHub-Event": "workflow_run"},
        )
        assert resp.status == 401
        data = await resp.json()
        assert "missing signature" in data["error"]

    async def test_invalid_signature_returns_401(self, webhook_app, aiohttp_client):
        webhook_app["webhook_secret"] = "my-secret"
        client = await aiohttp_client(webhook_app)

        payload = _make_workflow_run_payload()
        resp = await client.post(
            "/webhook/github",
            json=payload,
            headers={
                "X-GitHub-Event": "workflow_run",
                "X-Hub-Signature-256": "sha256=wrong",
            },
        )
        assert resp.status == 401
        data = await resp.json()
        assert "invalid signature" in data["error"]

    async def test_valid_signature_passes(self, webhook_app, aiohttp_client):
        secret = "test-webhook-secret"
        webhook_app["webhook_secret"] = secret
        client = await aiohttp_client(webhook_app)

        payload = _make_workflow_run_payload()
        body = json.dumps(payload).encode()
        sig = _sign_payload(secret, body)

        resp = await client.post(
            "/webhook/github",
            data=body,
            headers={
                "X-GitHub-Event": "workflow_run",
                "X-Hub-Signature-256": sig,
                "Content-Type": "application/json",
            },
        )
        # Should pass signature check (will hit "not configured" since no deps)
        assert resp.status == 200
        data = await resp.json()
        # It passes HMAC but no generator configured
        assert data["status"] == "ignored"
        assert data["reason"] == "not configured"
