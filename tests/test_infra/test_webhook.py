"""Tests for GitHub webhook dispatcher and event handlers."""

from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from strike.infra.webhook_handlers import (
    _is_strike_mentioned,
    _match_workflow,
    _strip_strike_trigger,
    handle_pull_request,
    handle_push,
    handle_workflow_run,
)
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


# ── Helpers ───────────────────────────────────────────────────────────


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


def _make_pr_payload(
    *,
    action: str = "labeled",
    labels: list[str] | None = None,
    repo_full_name: str = "dealmeridian/zeus_backend",
    pr_number: int = 42,
    head_sha: str = "abc123def456",
    sender_login: str = "testuser",
) -> dict:
    return {
        "action": action,
        "pull_request": {
            "number": pr_number,
            "labels": [{"name": l} for l in (labels or [])],
            "head": {"sha": head_sha},
        },
        "repository": {"full_name": repo_full_name},
        "sender": {"login": sender_login},
        "label": {"name": labels[-1] if labels else ""},
    }


@pytest.fixture
def base_deps() -> dict:
    """Minimal deps with no secret and no configured services."""
    return {
        "webhook_secret": "",
        "release_notes_generator": None,
        "github_client": None,
        "config": None,
        "bot_username": "",
        "review_session_manager": None,
        "repo_manager": None,
    }


# ── HMAC verification (unit test of the signing logic) ───────────────


def _sign_payload(secret: str, payload: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


class TestHMAC:
    def test_sign_matches(self):
        secret = "test-secret"
        body = b'{"action":"completed"}'
        sig = _sign_payload(secret, body)
        expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        assert hmac.compare_digest(sig, expected)

    def test_sign_mismatch(self):
        body = b'{"action":"completed"}'
        sig_a = _sign_payload("secret-a", body)
        sig_b = _sign_payload("secret-b", body)
        assert not hmac.compare_digest(sig_a, sig_b)


# ── workflow_run handler ──────────────────────────────────────────────


@pytest.mark.asyncio
class TestWorkflowRunHandler:
    async def test_failed_conclusion_ignored(self, base_deps):
        result = await handle_workflow_run(
            _make_workflow_run_payload(conclusion="failure"), base_deps,
        )
        assert result["reason"] == "not successful completion"

    async def test_in_progress_action_ignored(self, base_deps):
        result = await handle_workflow_run(
            _make_workflow_run_payload(action="in_progress"), base_deps,
        )
        assert result["reason"] == "not successful completion"

    async def test_no_dependencies_configured_ignored(self, base_deps):
        result = await handle_workflow_run(_make_workflow_run_payload(), base_deps)
        assert result["reason"] == "not configured"

    async def test_no_matching_workflow_ignored(self, base_deps):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        config = MagicMock()
        config.repos = repos

        base_deps["config"] = config
        base_deps["github_client"] = gh
        base_deps["release_notes_generator"] = MagicMock()

        result = await handle_workflow_run(
            _make_workflow_run_payload(workflow_path=".github/workflows/ci.yml"),
            base_deps,
        )
        assert result["reason"] == "no matching staging workflow"

    async def test_no_release_tag_ignored(self, base_deps):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        config = MagicMock()
        config.repos = repos

        base_deps["config"] = config
        base_deps["github_client"] = gh
        base_deps["release_notes_generator"] = MagicMock()

        result = await handle_workflow_run(_make_workflow_run_payload(), base_deps)
        assert result["reason"] == "no valid release tag in head_branch"

    async def test_successful_trigger_returns_accepted(self, base_deps):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        config = MagicMock()
        config.repos = repos

        base_deps["config"] = config
        base_deps["github_client"] = gh
        base_deps["release_notes_generator"] = AsyncMock()

        result = await handle_workflow_run(
            _make_workflow_run_payload(head_branch="v1.0.0-alpha.05"), base_deps,
        )
        assert result["status"] == "accepted"
        assert result["repo"] == "Zeus"
        assert result["tag"] == "v1.0.0-alpha.05"

    async def test_monorepo_app_trigger(self, base_deps):
        repos = _make_repos()
        gh = _make_github_client({"dealmeridian/apps-web": "UI Monorepo"})
        config = MagicMock()
        config.repos = repos

        base_deps["config"] = config
        base_deps["github_client"] = gh
        base_deps["release_notes_generator"] = AsyncMock()

        result = await handle_workflow_run(
            _make_workflow_run_payload(
                workflow_path=".github/workflows/athena-promote-staging.yaml",
                repo_full_name="dealmeridian/apps-web",
                head_branch="v2.0.0",
            ),
            base_deps,
        )
        assert result["status"] == "accepted"
        assert result["repo"] == "UI Monorepo"


# ── pull_request handler (label-based review) ─────────────────────────


@pytest.mark.asyncio
class TestPullRequestHandler:
    async def test_labeled_triggers_review(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        session_mgr = MagicMock()
        session_mgr.is_active.return_value = False

        base_deps["github_client"] = gh
        base_deps["review_session_manager"] = session_mgr

        result = await handle_pull_request(
            _make_pr_payload(action="labeled", labels=["strike-review"]), base_deps,
        )
        assert result["status"] == "accepted"
        assert result["action"] == "review_triggered"

    async def test_opened_with_label_triggers_review(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        session_mgr = MagicMock()

        base_deps["github_client"] = gh
        base_deps["review_session_manager"] = session_mgr

        result = await handle_pull_request(
            _make_pr_payload(action="opened", labels=["strike-review"]), base_deps,
        )
        assert result["status"] == "accepted"
        assert result["action"] == "review_triggered"

    async def test_labeled_without_review_label_ignored(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        session_mgr = MagicMock()

        base_deps["github_client"] = gh
        base_deps["review_session_manager"] = session_mgr

        result = await handle_pull_request(
            _make_pr_payload(action="labeled", labels=["bug"]), base_deps,
        )
        assert result["status"] == "ignored"
        assert result["reason"] == "no strike-review label"

    async def test_unlabeled_cancels_review(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        session_mgr = MagicMock()

        base_deps["github_client"] = gh
        base_deps["review_session_manager"] = session_mgr

        result = await handle_pull_request(
            _make_pr_payload(action="unlabeled", labels=["strike-review"]), base_deps,
        )
        assert result["status"] == "accepted"
        assert result["action"] == "review_cancelled"
        session_mgr.end_session.assert_called_once_with("Zeus:42")

    async def test_synchronize_queues_when_active(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        session_mgr = MagicMock()
        session_mgr.is_active.return_value = True

        base_deps["github_client"] = gh
        base_deps["review_session_manager"] = session_mgr

        result = await handle_pull_request(
            _make_pr_payload(
                action="synchronize",
                labels=["strike-review"],
                head_sha="newsha999",
            ),
            base_deps,
        )
        assert result["status"] == "accepted"
        assert result["action"] == "sync_queued"
        session_mgr.enqueue_sync_event.assert_called_once_with("Zeus:42", "newsha999")

    async def test_synchronize_triggers_fresh_review_when_inactive(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        session_mgr = MagicMock()
        session_mgr.is_active.return_value = False

        base_deps["github_client"] = gh
        base_deps["review_session_manager"] = session_mgr

        result = await handle_pull_request(
            _make_pr_payload(action="synchronize", labels=["strike-review"]),
            base_deps,
        )
        assert result["status"] == "accepted"
        assert result["action"] == "review_triggered"

    async def test_no_github_client_ignored(self, base_deps):
        result = await handle_pull_request(
            _make_pr_payload(action="labeled", labels=["strike-review"]), base_deps,
        )
        assert result["reason"] == "no github client"

    async def test_repo_not_configured_ignored(self, base_deps):
        gh = _make_github_client({})  # no repos configured
        base_deps["github_client"] = gh

        result = await handle_pull_request(
            _make_pr_payload(action="labeled", labels=["strike-review"]), base_deps,
        )
        assert result["reason"] == "repo not configured"

    async def test_no_review_manager_ignored(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        base_deps["github_client"] = gh
        base_deps["review_session_manager"] = None

        result = await handle_pull_request(
            _make_pr_payload(action="labeled", labels=["strike-review"]), base_deps,
        )
        assert result["reason"] == "review manager not configured"

    async def test_unhandled_action_ignored(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        session_mgr = MagicMock()
        base_deps["github_client"] = gh
        base_deps["review_session_manager"] = session_mgr

        result = await handle_pull_request(
            _make_pr_payload(action="closed", labels=["strike-review"]), base_deps,
        )
        assert result["status"] == "ignored"
        assert "unhandled action" in result["reason"]


# ── push handler ──────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestPushHandler:
    async def test_push_to_default_branch_triggers_sync(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        repos = _make_repos()
        config = MagicMock()
        config.repos = repos
        repo_manager = AsyncMock()

        base_deps["github_client"] = gh
        base_deps["config"] = config
        base_deps["repo_manager"] = repo_manager

        result = await handle_push(
            {
                "ref": "refs/heads/main",
                "repository": {"full_name": "dealmeridian/zeus_backend"},
            },
            base_deps,
        )
        assert result["status"] == "accepted"
        assert result["action"] == "repo_sync_triggered"

    async def test_push_to_non_default_branch_ignored(self, base_deps):
        gh = _make_github_client({"dealmeridian/zeus_backend": "Zeus"})
        repos = _make_repos()
        config = MagicMock()
        config.repos = repos

        base_deps["github_client"] = gh
        base_deps["config"] = config
        base_deps["repo_manager"] = MagicMock()

        result = await handle_push(
            {
                "ref": "refs/heads/feature-branch",
                "repository": {"full_name": "dealmeridian/zeus_backend"},
            },
            base_deps,
        )
        assert result["status"] == "ignored"


# ── Dispatcher routing (health.py) ───────────────────────────────────


class TestDispatcherRouting:
    """Verify the event→handler mapping in health.py."""

    def test_event_handler_map_has_all_events(self):
        from strike.infra.health import _EVENT_HANDLERS

        assert "workflow_run" in _EVENT_HANDLERS
        assert "pull_request" in _EVENT_HANDLERS
        assert "pull_request_review_comment" in _EVENT_HANDLERS
        assert "issue_comment" in _EVENT_HANDLERS
        assert "push" in _EVENT_HANDLERS


# ── Strike trigger detection ──────────────────────────────────────────

BOT = "strike-app[bot]"


class TestStrikeMentionDetection:
    def test_at_strike_mention(self):
        assert _is_strike_mentioned("hey @strike review this", BOT)

    def test_at_strike_at_start(self):
        assert _is_strike_mentioned("@strike review this", BOT)

    def test_slash_command_start_of_line(self):
        assert _is_strike_mentioned("/strike review this PR", BOT)

    def test_slash_command_after_text(self):
        assert _is_strike_mentioned("please /strike review", BOT)

    def test_slash_command_alone(self):
        assert _is_strike_mentioned("/strike", BOT)

    def test_no_trigger(self):
        assert not _is_strike_mentioned("just a normal comment", BOT)

    def test_partial_name_no_match(self):
        assert not _is_strike_mentioned("@strik review this", BOT)

    def test_slash_embedded_in_word_no_match(self):
        assert not _is_strike_mentioned("see http://example.com/strikethrough", BOT)


class TestStrikeTriggerStripping:
    def test_strip_at_strike(self):
        assert _strip_strike_trigger("@strike review this", BOT) == "review this"

    def test_strip_slash_command(self):
        assert _strip_strike_trigger("/strike review this", BOT) == "review this"

    def test_strip_slash_command_mid_text(self):
        result = _strip_strike_trigger("hey /strike review", BOT)
        assert "review" in result
        assert "/strike" not in result

    def test_strip_preserves_rest(self):
        assert _strip_strike_trigger("@strike explain the auth flow", BOT) == "explain the auth flow"
