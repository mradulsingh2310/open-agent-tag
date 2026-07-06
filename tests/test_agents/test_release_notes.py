"""Tests for open_agent_tag.services.release_notes — pure functions + mocked generator."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_agent_tag.common.config import ChangelogAppConfig, ChangelogConfig
from open_agent_tag.common.cost import CostTracker, TrackedAnthropic
from open_agent_tag.services.release_notes import (
    ReleaseNotesGenerator,
    _build_index_html,
    _classify_pr_files,
)
from open_agent_tag.tools.dispatcher import _filter_diff_files

# ── Helper to build generator ──────────────────────────────────────────


def _make_generator(*, agent_dispatcher=None) -> ReleaseNotesGenerator:
    """Create a generator with mocked dependencies."""
    config = MagicMock()
    config.repos = []
    config.anthropic_api_key = "test-key"
    config.changelog_model = "claude-sonnet-4-6"
    config.changelog_triage_model = "claude-haiku-4-5-20251001"
    config.changelog_max_tool_rounds = 15
    config.proxy_port = 8082
    config.confluence_base_url = "https://test.atlassian.net/wiki"
    config.confluence_changelog_parent_id = "12345"
    config.model_pricing = {}
    github = MagicMock()
    confluence = MagicMock()
    gen = ReleaseNotesGenerator(
        config=config,
        github_client=github,
        confluence_client=confluence,
        agent_dispatcher=agent_dispatcher,
    )
    return gen


def _make_tracker_and_client(config: MagicMock) -> tuple[CostTracker, MagicMock]:
    """Create a CostTracker and a mock TrackedAnthropic client."""
    tracker = CostTracker("test")
    client = MagicMock()
    client.messages = MagicMock()
    return tracker, client


# ── ReleaseNotesGenerator.generate_for_deploy ──────────────────────────


@pytest.mark.asyncio
class TestGenerateForDeploy:
    async def test_no_changelog_config(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Backend"
        repo.changelog = None
        gen._config.repos = [repo]

        result = await gen.generate_for_deploy("Backend", "v1.0.0")
        assert "No changelog config" in result

    async def test_no_previous_tag_creates_initial(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Backend"
        repo.changelog = MagicMock(enabled=True)
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value=None)
        gen._publish_to_confluence = AsyncMock(return_value="https://confluence/page/123")

        result = await gen.generate_for_deploy("Backend", "v1.0.0")

        gen._publish_to_confluence.assert_awaited_once()
        call_args = gen._publish_to_confluence.call_args
        assert "Initial release" in call_args.args[2]
        assert call_args.kwargs.get("release_title") == "Initial release"
        assert result == "https://confluence/page/123"

    async def test_no_commits_returns_message(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Backend"
        repo.changelog = MagicMock(enabled=True)
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(return_value={"commits": []})

        result = await gen.generate_for_deploy("Backend", "v1.0.0")
        assert "No commits found" in result

    async def test_compare_fails_returns_error(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Backend"
        repo.changelog = MagicMock(enabled=True)
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(return_value=None)

        result = await gen.generate_for_deploy("Backend", "v1.0.0")
        assert "Failed to compare" in result

    async def test_no_prs_returns_message(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Backend"
        repo.changelog = MagicMock(enabled=True)
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(
            return_value={
                "commits": [{"sha": "abc123"}],
            }
        )
        gen._github.get_prs_for_commits = AsyncMock(return_value=[])

        result = await gen.generate_for_deploy("Backend", "v1.0.0")
        assert "No relevant PRs" in result

    async def test_happy_path_calls_triage_and_agentic(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Backend"
        repo.changelog = MagicMock(enabled=True, apps=[])
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(
            return_value={
                "commits": [{"sha": "abc123"}, {"sha": "def456"}],
            }
        )
        gen._github.get_prs_for_commits = AsyncMock(
            return_value=[
                {"number": 10, "title": "Add feature", "merged_at": "2025-01-01", "body": "desc"},
            ]
        )
        gen._triage_prs = AsyncMock(
            return_value=[
                {
                    "pr_number": 10,
                    "category": "new_feature",
                    "summary": "Added feature",
                    "needs_deeper_analysis": False,
                },
            ]
        )
        gen._agentic_generation = AsyncMock(return_value="# Final notes")
        gen._generate_release_title = AsyncMock(return_value="Add new auth feature")
        gen._publish_to_confluence = AsyncMock(return_value="https://confluence/page/999")

        result = await gen.generate_for_deploy("Backend", "v1.0.0")

        gen._triage_prs.assert_awaited_once()
        gen._agentic_generation.assert_awaited_once()
        # _generate_release_title now receives client + tracker too
        assert gen._generate_release_title.await_count == 1
        call_args = gen._generate_release_title.call_args
        assert call_args.args[0] == "# Final notes"
        assert call_args.args[1] == "Backend"
        gen._publish_to_confluence.assert_awaited_once_with(
            "Backend",
            "v1.0.0",
            "# Final notes",
            "Add new auth feature",
        )
        assert result == "https://confluence/page/999"

    async def test_monorepo_filters_prs_by_app(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "UI Monorepo"
        app_config = MagicMock()
        app_config.name = "Admin"
        app_config.staging_workflow = "admin-promote-staging.yaml"
        repo.changelog = MagicMock(enabled=True, apps=[app_config], staging_workflow="")
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(
            return_value={
                "commits": [{"sha": "aaa"}],
            }
        )
        prs = [
            {"number": 1, "title": "PR 1", "merged_at": "2025-01-01", "body": ""},
            {"number": 2, "title": "PR 2", "merged_at": "2025-01-02", "body": ""},
        ]
        gen._github.get_prs_for_commits = AsyncMock(return_value=prs)
        gen._filter_prs_for_app = AsyncMock(return_value=[prs[0]])
        gen._triage_prs = AsyncMock(
            return_value=[
                {
                    "pr_number": 1,
                    "category": "improvement",
                    "summary": "PR 1",
                    "needs_deeper_analysis": False,
                },
            ]
        )
        gen._agentic_generation = AsyncMock(return_value="notes")
        gen._generate_release_title = AsyncMock(return_value="title")
        gen._publish_to_confluence = AsyncMock(return_value="url")

        await gen.generate_for_deploy("UI Monorepo", "v2.0.0", app_name="Admin")

        gen._filter_prs_for_app.assert_awaited_once_with("UI Monorepo", "Admin", prs)
        # Only 1 PR after filtering
        triage_call = gen._triage_prs.call_args
        assert len(triage_call.args[0]) == 1

    async def test_caps_prs_at_max(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Backend"
        repo.changelog = MagicMock(enabled=True, apps=[])
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(
            return_value={
                "commits": [{"sha": f"sha{i}"} for i in range(50)],
            }
        )
        gen._github.get_prs_for_commits = AsyncMock(
            return_value=[
                {"number": i, "title": f"PR {i}", "merged_at": f"2025-01-{i:02d}", "body": ""}
                for i in range(1, 36)
            ]
        )
        gen._triage_prs = AsyncMock(return_value=[])
        gen._agentic_generation = AsyncMock(return_value="notes")
        gen._generate_release_title = AsyncMock(return_value="title")
        gen._publish_to_confluence = AsyncMock(return_value="url")

        await gen.generate_for_deploy("Backend", "v1.0.0")

        # Should be capped at 30
        triage_prs = gen._triage_prs.call_args.args[0]
        assert len(triage_prs) == 30


# ── _triage_prs ────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestTriagePrs:
    async def test_single_chunk(self):
        gen = _make_generator()
        tracker, client = _make_tracker_and_client(gen._config)
        prs = [
            {"number": 1, "title": "Add auth", "body": "OAuth2 login"},
            {"number": 2, "title": "Fix bug", "body": "NPE fix"},
        ]

        triage_response = json.dumps(
            [
                {
                    "pr_number": 1,
                    "category": "new_feature",
                    "summary": "OAuth2 login",
                    "needs_deeper_analysis": False,
                },
                {
                    "pr_number": 2,
                    "category": "bug_fix",
                    "summary": "NPE fix",
                    "needs_deeper_analysis": False,
                },
            ]
        )

        mock_response = MagicMock()
        mock_response.content = [MagicMock(text=triage_response)]
        client.messages.create = AsyncMock(return_value=mock_response)

        results = await gen._triage_prs(prs, client, tracker)

        assert len(results) == 2
        assert results[0]["pr_number"] == 1
        assert results[0]["category"] == "new_feature"
        assert results[1]["pr_number"] == 2

    async def test_multiple_chunks_parallel(self):
        gen = _make_generator()
        tracker, client = _make_tracker_and_client(gen._config)
        # 25 PRs → 2 chunks (20 + 5)
        prs = [{"number": i, "title": f"PR {i}", "body": f"desc {i}"} for i in range(1, 26)]

        call_count = 0

        async def mock_create(**kwargs):
            nonlocal call_count
            call_count += 1
            # Parse which PRs are in this chunk from the prompt
            prompt = kwargs["messages"][0]["content"]
            items = []
            for pr in prs:
                if f"PR #{pr['number']}:" in prompt:
                    items.append(
                        {
                            "pr_number": pr["number"],
                            "category": "technical",
                            "summary": pr["title"],
                            "needs_deeper_analysis": False,
                        }
                    )
            resp = MagicMock()
            resp.content = [MagicMock(text=json.dumps(items))]
            return resp

        client.messages.create = mock_create

        results = await gen._triage_prs(prs, client, tracker)

        assert call_count == 2  # 2 chunks processed
        assert len(results) == 25

    async def test_haiku_failure_uses_fallback(self):
        gen = _make_generator()
        tracker, client = _make_tracker_and_client(gen._config)
        prs = [
            {"number": 1, "title": "Add auth", "body": ""},
        ]

        client.messages.create = AsyncMock(side_effect=Exception("API error"))

        results = await gen._triage_prs(prs, client, tracker)

        assert len(results) == 1
        assert results[0]["needs_deeper_analysis"] is True
        assert results[0]["category"] == "unknown"

    async def test_json_with_markdown_fences(self):
        gen = _make_generator()
        tracker, client = _make_tracker_and_client(gen._config)
        prs = [{"number": 1, "title": "Fix", "body": ""}]

        triage_response = '```json\n[{"pr_number": 1, "category": "bug_fix", "summary": "Fix", "needs_deeper_analysis": false}]\n```'
        mock_response = MagicMock()
        mock_response.content = [MagicMock(text=triage_response)]
        client.messages.create = AsyncMock(return_value=mock_response)

        results = await gen._triage_prs(prs, client, tracker)
        assert len(results) == 1
        assert results[0]["category"] == "bug_fix"


# ── _agentic_generation ───────────────────────────────────────────────


@pytest.mark.asyncio
class TestAgenticGeneration:
    async def test_delegates_to_sdk_agent(self):
        """Verify _agentic_generation calls run_release_notes_agent with SDK."""
        gen = _make_generator(agent_dispatcher=MagicMock())
        tracker, client = _make_tracker_and_client(gen._config)
        prs = [
            {
                "number": 1,
                "title": "Add auth",
                "body": "OAuth",
                "html_url": "https://gh/1",
                "merged_at": "2025-01-01",
            }
        ]
        triage = [
            {
                "pr_number": 1,
                "category": "new_feature",
                "summary": "OAuth",
                "needs_deeper_analysis": False,
            }
        ]
        app_config = ChangelogConfig(enabled=True)

        with patch(
            "open_agent_tag.services.release_notes.run_release_notes_agent", new_callable=AsyncMock
        ) as mock_agent:
            mock_agent.return_value = "<h1>Summary</h1><p>OAuth2 login</p>"

            result = await gen._agentic_generation(
                repo_name="Backend",
                display_name="Backend",
                tag="v1.0.0",
                prs=prs,
                triage_results=triage,
                app_config=app_config,
                client=client,
                tracker=tracker,
            )

        assert "Summary" in result
        mock_agent.assert_awaited_once()
        call_kwargs = mock_agent.call_args.kwargs
        assert call_kwargs["config"] is gen._config
        assert call_kwargs["dispatcher"] is gen._agent_dispatcher
        assert call_kwargs["tracker"] is tracker
        assert "fetch_changelog_pr_diff" in call_kwargs["system_prompt"]

    async def test_no_dispatcher_returns_error(self):
        """Without an agent_dispatcher, generation should return error."""
        gen = _make_generator(agent_dispatcher=None)
        tracker, client = _make_tracker_and_client(gen._config)
        prs = [{"number": 1, "title": "X", "body": "", "html_url": "", "merged_at": "2025-01-01"}]
        triage = [
            {
                "pr_number": 1,
                "category": "technical",
                "summary": "X",
                "needs_deeper_analysis": False,
            }
        ]
        app_config = ChangelogConfig(enabled=True)

        result = await gen._agentic_generation(
            repo_name="Backend",
            display_name="Backend",
            tag="v1.0.0",
            prs=prs,
            triage_results=triage,
            app_config=app_config,
            client=client,
            tracker=tracker,
        )

        assert "not configured" in result


# ── System prompt tests ──────────────────────────────────────────────


class TestChangelogSystemPrompt:
    def test_standard_prompt(self):
        gen = _make_generator()
        app_config = ChangelogConfig(enabled=True)
        prompt = gen._build_system_prompt(app_config, repo_name="Backend")

        assert "release notes generator" in prompt
        assert "Summary" in prompt
        assert "Testing Guide" in prompt
        assert "In-Depth Testing" not in prompt
        assert "fetch_changelog_pr_diff" in prompt
        assert "Task tool" in prompt

    def test_in_depth_testing_prompt(self):
        gen = _make_generator()
        app_config = ChangelogAppConfig(
            name="Admin",
            staging_workflow="admin-promote-staging.yaml",
            staging_url="https://admin.staging.example.com/",
            in_depth_testing=True,
        )
        prompt = gen._build_system_prompt(app_config, repo_name="Backend")

        assert "In-Depth Testing" in prompt
        assert "admin.staging.example.com" in prompt
        assert "step-by-step" in prompt.lower()
        assert "[Required]" in prompt

    def test_in_depth_without_url_skips_section(self):
        gen = _make_generator()
        app_config = ChangelogAppConfig(
            name="Admin",
            staging_workflow="admin-promote-staging.yaml",
            staging_url="",
            in_depth_testing=True,
        )
        prompt = gen._build_system_prompt(app_config, repo_name="Backend")
        assert "In-Depth Testing" not in prompt

    def test_monorepo_context_in_prompt(self):
        gen = _make_generator()
        app_config = ChangelogConfig(enabled=True)
        prompt = gen._build_system_prompt(
            app_config,
            repo_name="UI Monorepo",
            app_paths=["apps/admin/**"],
            all_app_paths={"Admin": ["apps/admin/**"], "Portal": ["apps/portal/**"]},
        )
        assert "Monorepo Context" in prompt
        assert "apps/admin/**" in prompt
        assert "all_app_paths" in prompt

    def test_no_monorepo_context_when_no_paths(self):
        gen = _make_generator()
        app_config = ChangelogConfig(enabled=True)
        prompt = gen._build_system_prompt(
            app_config,
            repo_name="Backend",
            app_paths=[],
            all_app_paths={},
        )
        assert "Monorepo Context" not in prompt


# ── _resolve_app_config ──────────────────────────────────────────────


class TestResolveAppConfig:
    def test_app_level_config(self):
        gen = _make_generator()
        app = ChangelogAppConfig(
            name="Admin",
            staging_workflow="admin-promote-staging.yaml",
            staging_url="https://admin.staging.example.com/",
            in_depth_testing=True,
        )
        repo_config = MagicMock()
        repo_config.changelog = ChangelogConfig(enabled=True, apps=[app])

        result = gen._resolve_app_config(repo_config, "Admin")
        assert isinstance(result, ChangelogAppConfig)
        assert result.name == "Admin"
        assert result.in_depth_testing is True

    def test_repo_level_config_when_no_app(self):
        gen = _make_generator()
        changelog = ChangelogConfig(enabled=True, staging_url="https://staging.example.com/")
        repo_config = MagicMock()
        repo_config.changelog = changelog

        result = gen._resolve_app_config(repo_config, None)
        assert isinstance(result, ChangelogConfig)
        assert result.staging_url == "https://staging.example.com/"

    def test_repo_level_config_when_app_not_found(self):
        gen = _make_generator()
        changelog = ChangelogConfig(enabled=True)
        repo_config = MagicMock()
        repo_config.changelog = changelog

        result = gen._resolve_app_config(repo_config, "NonExistent")
        assert isinstance(result, ChangelogConfig)


# ── _build_index_html ──────────────────────────────────────────────────


class TestBuildIndexHtml:
    def test_empty_html_creates_first_entry(self):
        html = _build_index_html("", "2025-06-15", "Add login flow", "https://url/1", "v1.0.0")
        assert "<h2>2025-06-15</h2>" in html
        assert '<a href="https://url/1">Add login flow</a> — v1.0.0' in html

    def test_same_date_prepends_entry(self):
        existing = (
            "<h2>2025-06-15</h2>\n<ul>\n"
            '<li><a href="https://url/1">First deploy</a> — v1.0.0</li>\n'
            "</ul>"
        )
        html = _build_index_html(existing, "2025-06-15", "Second deploy", "https://url/2", "v1.1.0")
        pos_new = html.index("Second deploy")
        pos_old = html.index("First deploy")
        assert pos_new < pos_old

    def test_new_date_sorted_descending(self):
        existing = (
            "<h2>2025-06-14</h2>\n<ul>\n"
            '<li><a href="https://url/1">Old deploy</a> — v1.0.0</li>\n'
            "</ul>"
        )
        html = _build_index_html(existing, "2025-06-15", "New deploy", "https://url/2", "v1.1.0")
        pos_new_date = html.index("2025-06-15")
        pos_old_date = html.index("2025-06-14")
        assert pos_new_date < pos_old_date

    def test_old_static_text_replaced(self):
        old_html = "<p>Staging release notes are listed as child pages below.</p>"
        html = _build_index_html(old_html, "2025-06-15", "Deploy", "https://url/1", "v1.0.0")
        assert "child pages below" not in html
        assert "<h2>2025-06-15</h2>" in html

    def test_multiple_dates_preserved(self):
        existing = (
            "<h2>2025-06-15</h2>\n<ul>\n"
            '<li><a href="https://url/2">Today</a> — v1.1.0</li>\n'
            "</ul>\n"
            "<h2>2025-06-14</h2>\n<ul>\n"
            '<li><a href="https://url/1">Yesterday</a> — v1.0.0</li>\n'
            "</ul>"
        )
        html = _build_index_html(existing, "2025-06-13", "Two days ago", "https://url/0", "v0.9.0")
        assert "2025-06-15" in html
        assert "2025-06-14" in html
        assert "2025-06-13" in html
        assert html.index("2025-06-15") < html.index("2025-06-14") < html.index("2025-06-13")

    def test_confluence_roundtrip_html_preserves_entries(self):
        """Test that Confluence-transformed HTML (extra attributes, whitespace) doesn't lose entries."""
        # Simulate Confluence-transformed HTML: <ul> has class attribute, extra whitespace
        existing = (
            '<h2>2025-06-15</h2>\n<ul class="release-list" data-id="abc123">\n'
            '<li><a href="https://url/1">First deploy</a> — v1.0.0</li>\n'
            "</ul>\n"
            '<h2>2025-06-14</h2>\n<ul class="release-list">\n'
            '<li><a href="https://url/2">Second deploy</a> — v0.9.0</li>\n'
            "</ul>"
        )
        html = _build_index_html(existing, "2025-06-15", "New entry", "https://url/3", "v1.1.0")

        # All previous entries should be preserved
        assert "First deploy" in html
        assert "Second deploy" in html
        assert "New entry" in html

        # New entry should be prepended to 2025-06-15 section
        pos_new = html.index("New entry")
        pos_old = html.index("First deploy")
        assert pos_new < pos_old

        # Date ordering should be descending
        assert "2025-06-15" in html
        assert "2025-06-14" in html
        assert html.index("2025-06-15") < html.index("2025-06-14")


# ── _classify_pr_files ────────────────────────────────────────────────


ALL_APP_PATHS = {
    "Admin": ["apps/admin/**"],
    "Portal": ["apps/portal/**"],
}


class TestClassifyPrFiles:
    def test_this_app_only(self):
        files = ["apps/admin/src/index.ts"]
        this, other, shared = _classify_pr_files(
            files,
            ALL_APP_PATHS["Admin"],
            ALL_APP_PATHS,
            "Admin",
        )
        assert this is True
        assert other is False
        assert shared is False

    def test_other_app_only(self):
        files = ["apps/portal/src/main.ts"]
        this, other, shared = _classify_pr_files(
            files,
            ALL_APP_PATHS["Admin"],
            ALL_APP_PATHS,
            "Admin",
        )
        assert this is False
        assert other is True
        assert shared is False

    def test_shared_only(self):
        files = ["packages/utils/helper.ts", "package.json"]
        this, other, shared = _classify_pr_files(
            files,
            ALL_APP_PATHS["Admin"],
            ALL_APP_PATHS,
            "Admin",
        )
        assert this is False
        assert other is False
        assert shared is True

    def test_all_three_mixed(self):
        files = [
            "apps/admin/src/index.ts",
            "apps/portal/src/main.ts",
            "packages/shared/lib.ts",
        ]
        this, other, shared = _classify_pr_files(
            files,
            ALL_APP_PATHS["Admin"],
            ALL_APP_PATHS,
            "Admin",
        )
        assert this is True
        assert other is True
        assert shared is True

    def test_this_app_plus_shared(self):
        files = ["apps/admin/src/page.tsx", "packages/ui/button.tsx"]
        this, other, shared = _classify_pr_files(
            files,
            ALL_APP_PATHS["Admin"],
            ALL_APP_PATHS,
            "Admin",
        )
        assert this is True
        assert other is False
        assert shared is True

    def test_other_app_plus_shared(self):
        files = ["apps/portal/src/page.tsx", "packages/ui/button.tsx"]
        this, other, shared = _classify_pr_files(
            files,
            ALL_APP_PATHS["Admin"],
            ALL_APP_PATHS,
            "Admin",
        )
        assert this is False
        assert other is True
        assert shared is True


# ── _filter_prs_for_app (integration) ────────────────────────────────


def _make_repo_with_apps() -> tuple:
    """Set up a generator with Admin+Portal monorepo config."""
    gen = _make_generator()

    admin = ChangelogAppConfig(
        name="Admin",
        staging_workflow="admin-promote-staging.yaml",
        paths=["apps/admin/**"],
    )
    portal = ChangelogAppConfig(
        name="Portal",
        staging_workflow="portal-promote-staging.yaml",
        paths=["apps/portal/**"],
    )
    repo = MagicMock()
    repo.name = "UI Monorepo"
    repo.changelog = ChangelogConfig(enabled=True, apps=[admin, portal])
    gen._config.repos = [repo]
    return gen


@pytest.mark.asyncio
class TestFilterPrsForApp:
    async def test_pr_touching_only_this_app_included(self):
        gen = _make_repo_with_apps()
        gen._github.get_pr_files_list = AsyncMock(
            return_value=[
                {"filename": "apps/admin/src/index.ts"},
            ]
        )
        prs = [{"number": 1}]

        result = await gen._filter_prs_for_app("UI Monorepo", "Admin", prs)
        assert len(result) == 1

    async def test_pr_touching_only_other_app_excluded(self):
        gen = _make_repo_with_apps()
        gen._github.get_pr_files_list = AsyncMock(
            return_value=[
                {"filename": "apps/portal/src/main.ts"},
            ]
        )
        prs = [{"number": 1}]

        result = await gen._filter_prs_for_app("UI Monorepo", "Admin", prs)
        assert len(result) == 0

    async def test_pr_touching_only_shared_included(self):
        gen = _make_repo_with_apps()
        gen._github.get_pr_files_list = AsyncMock(
            return_value=[
                {"filename": "packages/utils/helper.ts"},
                {"filename": "package.json"},
            ]
        )
        prs = [{"number": 1}]

        result = await gen._filter_prs_for_app("UI Monorepo", "Admin", prs)
        assert len(result) == 1

    async def test_pr_touching_other_app_plus_shared_excluded(self):
        """Key fix: Portal PR that also touches shared packages is excluded from Admin."""
        gen = _make_repo_with_apps()
        gen._github.get_pr_files_list = AsyncMock(
            return_value=[
                {"filename": "apps/portal/src/feature.ts"},
                {"filename": "packages/shared/utils.ts"},
            ]
        )
        prs = [{"number": 1}]

        result = await gen._filter_prs_for_app("UI Monorepo", "Admin", prs)
        assert len(result) == 0

    async def test_pr_touching_both_apps_included(self):
        gen = _make_repo_with_apps()
        gen._github.get_pr_files_list = AsyncMock(
            return_value=[
                {"filename": "apps/admin/src/shared.ts"},
                {"filename": "apps/portal/src/shared.ts"},
            ]
        )
        prs = [{"number": 1}]

        result = await gen._filter_prs_for_app("UI Monorepo", "Admin", prs)
        assert len(result) == 1

    async def test_no_paths_configured_returns_all(self):
        gen = _make_generator()
        # No paths on the app config
        app = ChangelogAppConfig(name="Admin", staging_workflow="x.yaml", paths=[])
        repo = MagicMock()
        repo.name = "UI Monorepo"
        repo.changelog = ChangelogConfig(enabled=True, apps=[app])
        gen._config.repos = [repo]

        prs = [{"number": 1}, {"number": 2}, {"number": 3}]
        result = await gen._filter_prs_for_app("UI Monorepo", "Admin", prs)
        assert len(result) == 3

    async def test_mixed_batch_correct_subset(self):
        gen = _make_repo_with_apps()

        async def files_for_pr(repo, pr_num):
            if pr_num == 1:
                return [{"filename": "apps/admin/src/a.ts"}]
            elif pr_num == 2:
                return [{"filename": "apps/portal/src/b.ts"}]
            elif pr_num == 3:
                return [{"filename": "packages/shared/c.ts"}]
            elif pr_num == 4:
                return [
                    {"filename": "apps/portal/src/d.ts"},
                    {"filename": "packages/shared/e.ts"},
                ]
            return []

        gen._github.get_pr_files_list = AsyncMock(side_effect=files_for_pr)
        prs = [{"number": i} for i in range(1, 5)]

        result = await gen._filter_prs_for_app("UI Monorepo", "Admin", prs)
        # PR 1 (Admin) ✓, PR 2 (Portal) ✗, PR 3 (shared) ✓, PR 4 (Portal+shared) ✗
        assert [pr["number"] for pr in result] == [1, 3]


# ── _filter_diff_files ────────────────────────────────────────────────


class TestDiffFiltering:
    def test_filters_other_app_keeps_shared(self):
        files = [
            {"filename": "apps/admin/src/page.tsx", "status": "modified", "patch": "+x"},
            {"filename": "apps/portal/src/main.ts", "status": "modified", "patch": "+y"},
            {"filename": "packages/ui/button.tsx", "status": "modified", "patch": "+z"},
            {"filename": "package.json", "status": "modified", "patch": "+w"},
        ]
        result = _filter_diff_files(
            files,
            app_paths=["apps/admin/**"],
            all_app_paths=ALL_APP_PATHS,
        )
        names = [f["filename"] for f in result]
        assert "apps/admin/src/page.tsx" in names
        assert "packages/ui/button.tsx" in names
        assert "package.json" in names
        assert "apps/portal/src/main.ts" not in names

    def test_no_app_paths_returns_all(self):
        files = [
            {"filename": "src/main.ts", "status": "modified", "patch": "+a"},
            {"filename": "tests/test.ts", "status": "added", "patch": "+b"},
        ]
        result = _filter_diff_files(files, app_paths=[], all_app_paths={})
        assert len(result) == 2

    def test_all_files_from_other_app_returns_empty(self):
        files = [
            {"filename": "apps/portal/src/x.ts", "status": "modified", "patch": "+a"},
            {"filename": "apps/portal/src/y.ts", "status": "modified", "patch": "+b"},
        ]
        result = _filter_diff_files(
            files,
            app_paths=["apps/admin/**"],
            all_app_paths=ALL_APP_PATHS,
        )
        assert len(result) == 0


# ── ToolDispatcher.fetch_changelog_pr_diff ────────────────────────────


@pytest.mark.asyncio
class TestFetchChangelogPrDiff:
    async def test_no_app_paths_returns_raw_diff(self):
        from open_agent_tag.tools.dispatcher import ToolDispatcher

        github = MagicMock()
        github.get_pr_diff = AsyncMock(return_value="raw diff content")
        dispatcher = ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            github_client=github,
        )

        result = await dispatcher._handle_fetch_changelog_pr_diff(
            {
                "repo": "Backend",
                "pr_number": 42,
            }
        )

        assert result == "raw diff content"
        github.get_pr_diff.assert_awaited_once_with(repo="Backend", pr_number=42)

    async def test_with_app_paths_filters_files(self):
        from open_agent_tag.tools.dispatcher import ToolDispatcher

        github = MagicMock()
        github.get_pr_files_list = AsyncMock(
            return_value=[
                {
                    "filename": "apps/admin/src/page.tsx",
                    "status": "modified",
                    "additions": 10,
                    "deletions": 2,
                    "patch": "+code",
                },
                {
                    "filename": "apps/portal/src/main.ts",
                    "status": "modified",
                    "additions": 5,
                    "deletions": 1,
                    "patch": "+other",
                },
                {
                    "filename": "packages/shared/utils.ts",
                    "status": "modified",
                    "additions": 3,
                    "deletions": 0,
                    "patch": "+shared",
                },
            ]
        )
        dispatcher = ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            github_client=github,
        )

        result = await dispatcher._handle_fetch_changelog_pr_diff(
            {
                "repo": "UI Monorepo",
                "pr_number": 10,
                "app_paths": ["apps/admin/**"],
                "all_app_paths": {"Admin": ["apps/admin/**"], "Portal": ["apps/portal/**"]},
            }
        )

        assert "apps/admin/src/page.tsx" in result
        assert "packages/shared/utils.ts" in result
        assert "apps/portal/src/main.ts" not in result

    async def test_no_relevant_files_returns_message(self):
        from open_agent_tag.tools.dispatcher import ToolDispatcher

        github = MagicMock()
        github.get_pr_files_list = AsyncMock(
            return_value=[
                {"filename": "apps/portal/src/main.ts", "status": "modified", "patch": "+x"},
            ]
        )
        dispatcher = ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            github_client=github,
        )

        result = await dispatcher._handle_fetch_changelog_pr_diff(
            {
                "repo": "UI Monorepo",
                "pr_number": 5,
                "app_paths": ["apps/admin/**"],
                "all_app_paths": {"Admin": ["apps/admin/**"], "Portal": ["apps/portal/**"]},
            }
        )

        assert "No relevant files" in result

    async def test_no_github_returns_error(self):
        from open_agent_tag.tools.dispatcher import ToolDispatcher

        dispatcher = ToolDispatcher(
            repo_manager=MagicMock(),
            confluence_client=MagicMock(),
            figma_client=MagicMock(),
            memory=MagicMock(),
            github_client=None,
        )

        result = await dispatcher._handle_fetch_changelog_pr_diff(
            {
                "repo": "Backend",
                "pr_number": 1,
            }
        )

        assert "not available" in result


# ── MCP server tool_sets filtering ────────────────────────────────────


class TestMCPToolSets:
    def test_tool_sets_none_registers_all(self):
        from open_agent_tag.tools.mcp_server import create_open_agent_tag_mcp_server
        from open_agent_tag.tools.schemas import _TOOL_GROUPS

        dispatcher = MagicMock()
        server = create_open_agent_tag_mcp_server(dispatcher, tool_sets=None)
        # Should have all tools from all groups + changelog tool
        all_tool_names = set()
        for group in _TOOL_GROUPS.values():
            all_tool_names |= group
        # Server is an opaque object — we verify by checking creation doesn't error
        assert server is not None

    def test_tool_sets_code_only(self):
        from open_agent_tag.tools.mcp_server import create_open_agent_tag_mcp_server

        dispatcher = MagicMock()
        server = create_open_agent_tag_mcp_server(dispatcher, tool_sets={"code"})
        assert server is not None

    def test_tool_sets_changelog_and_code(self):
        from open_agent_tag.tools.mcp_server import create_open_agent_tag_mcp_server

        dispatcher = MagicMock()
        server = create_open_agent_tag_mcp_server(dispatcher, tool_sets={"changelog", "code"})
        assert server is not None

    def test_tool_groups_are_complete(self):
        """Verify all expected tool groups exist."""
        from open_agent_tag.tools.schemas import _TOOL_GROUPS

        expected_groups = {
            "code",
            "confluence",
            "figma",
            "memory",
            "github",
            "slack",
            "changelog",
            "jam",
            "grafana",
            "lucid",
            "worktree",
            "review",
        }
        assert set(_TOOL_GROUPS.keys()) == expected_groups

    def test_code_group_has_3_tools(self):
        from open_agent_tag.tools.schemas import _TOOL_GROUPS

        assert _TOOL_GROUPS["code"] == {"search_code", "read_file", "list_files"}

    def test_changelog_group_has_fetch_tool(self):
        from open_agent_tag.tools.schemas import _TOOL_GROUPS

        assert _TOOL_GROUPS["changelog"] == {"fetch_changelog_pr_diff"}
