"""Tests for strike.services.release_notes — pure functions + mocked generator."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from strike.services.release_notes import (
    ReleaseNotesGenerator,
    _build_index_html,
    _inline_md,
    _is_low_priority,
    _markdown_to_confluence_html,
)


# ── _is_low_priority ──────────────────────────────────────────────────


class TestIsLowPriority:
    def test_test_file(self):
        assert _is_low_priority("src/auth.test.ts") is True

    def test_spec_file(self):
        assert _is_low_priority("components/Button.spec.tsx") is True

    def test_python_test(self):
        assert _is_low_priority("tests/test_handler.py") is True

    def test_python_test_suffix(self):
        assert _is_low_priority("handlers/auth_test.py") is True

    def test_json_config(self):
        assert _is_low_priority("package.json") is True

    def test_yaml_config(self):
        assert _is_low_priority("config/settings.yaml") is True

    def test_lock_file(self):
        assert _is_low_priority("yarn.lock") is True

    def test_markdown(self):
        assert _is_low_priority("README.md") is True

    def test_source_file_high_priority(self):
        assert _is_low_priority("src/auth/handler.py") is False

    def test_tsx_component(self):
        assert _is_low_priority("components/Dashboard.tsx") is False

    def test_java_file(self):
        assert _is_low_priority("src/main/Service.java") is False

    def test_nested_path_uses_basename(self):
        assert _is_low_priority("deeply/nested/path/utils.py") is False

    def test_config_in_name(self):
        assert _is_low_priority("webpack.config.js") is True


# ── _inline_md ─────────────────────────────────────────────────────────


class TestInlineMd:
    def test_bold(self):
        assert _inline_md("**hello**") == "<strong>hello</strong>"

    def test_italic(self):
        assert _inline_md("*world*") == "<em>world</em>"

    def test_code(self):
        assert _inline_md("`foo()`") == "<code>foo()</code>"

    def test_link(self):
        assert _inline_md("[click](https://example.com)") == '<a href="https://example.com">click</a>'

    def test_mixed(self):
        result = _inline_md("**bold** and `code`")
        assert "<strong>bold</strong>" in result
        assert "<code>code</code>" in result

    def test_plain_text_unchanged(self):
        assert _inline_md("no formatting here") == "no formatting here"


# ── _markdown_to_confluence_html ───────────────────────────────────────


class TestMarkdownToConfluenceHtml:
    def test_heading_h1(self):
        html = _markdown_to_confluence_html("# Title")
        assert "<h1>Title</h1>" in html

    def test_heading_h2(self):
        html = _markdown_to_confluence_html("## Subtitle")
        assert "<h2>Subtitle</h2>" in html

    def test_heading_h3(self):
        html = _markdown_to_confluence_html("### Section")
        assert "<h3>Section</h3>" in html

    def test_unordered_list(self):
        html = _markdown_to_confluence_html("- item one\n- item two")
        assert "<ul>" in html
        assert "<li>item one</li>" in html
        assert "<li>item two</li>" in html
        assert "</ul>" in html

    def test_bullet_list_star_syntax(self):
        html = _markdown_to_confluence_html("* alpha\n* beta")
        assert "<li>alpha</li>" in html
        assert "<li>beta</li>" in html

    def test_list_closes_before_paragraph(self):
        html = _markdown_to_confluence_html("- item\n\nParagraph after")
        assert "</ul>" in html
        lines = html.split("\n")
        ul_close = next(i for i, l in enumerate(lines) if "</ul>" in l)
        para = next(i for i, l in enumerate(lines) if "Paragraph after" in l)
        assert ul_close < para

    def test_code_block(self):
        md = "```python\nprint('hi')\n```"
        html = _markdown_to_confluence_html(md)
        assert 'ac:name="code"' in html
        assert 'ac:name="language">python' in html
        assert "print('hi')" in html
        assert "CDATA" in html

    def test_code_block_default_language(self):
        md = "```\nsome code\n```"
        html = _markdown_to_confluence_html(md)
        assert 'ac:name="language">text' in html

    def test_horizontal_rule(self):
        html = _markdown_to_confluence_html("---")
        assert "<hr />" in html

    def test_paragraph(self):
        html = _markdown_to_confluence_html("Just a paragraph.")
        assert "<p>Just a paragraph.</p>" in html

    def test_empty_line_becomes_p_break(self):
        html = _markdown_to_confluence_html("line one\n\nline two")
        assert "<p />" in html

    def test_inline_formatting_in_heading(self):
        html = _markdown_to_confluence_html("## **Bold** heading")
        assert "<h2><strong>Bold</strong> heading</h2>" in html

    def test_full_document(self):
        md = (
            "# Release v1.0\n"
            "\n"
            "## Summary\n"
            "A brief overview.\n"
            "\n"
            "## Changes\n"
            "- Added auth\n"
            "- Fixed bug\n"
            "\n"
            "Done."
        )
        html = _markdown_to_confluence_html(md)
        assert "<h1>Release v1.0</h1>" in html
        assert "<h2>Summary</h2>" in html
        assert "<li>Added auth</li>" in html
        assert "<p>Done.</p>" in html


# ── ReleaseNotesGenerator._build_prompt ────────────────────────────────


def _make_generator() -> ReleaseNotesGenerator:
    """Create a generator with mocked dependencies."""
    config = MagicMock()
    config.repos = []
    config.anthropic_api_key = "test-key"
    config.changelog_model = "claude-sonnet-4-5-20250929"
    config.confluence_base_url = "https://test.atlassian.net/wiki"
    config.confluence_changelog_parent_id = "12345"
    github = MagicMock()
    confluence = MagicMock()
    with patch("strike.services.release_notes.anthropic"):
        gen = ReleaseNotesGenerator(config=config, github_client=github, confluence_client=confluence)
    return gen


class TestBuildPrompt:
    def test_first_pr_includes_structure(self):
        gen = _make_generator()
        prompt = gen._build_prompt(
            display_name="Zeus",
            tag="v1.0.0",
            pr_number=42,
            pr_title="Add auth",
            pr_url="https://github.com/org/repo/pull/42",
            pr_body="Implements login",
            diff_text="some diff",
            file_contents="some content",
            accumulated_notes="",
            is_first=True,
            is_last=False,
        )
        assert "## Summary" in prompt
        assert "## Testing Guide" in prompt
        assert "PR #42" in prompt
        assert "Add auth" in prompt
        assert "Generate the COMPLETE" in prompt
        assert "https://github.com/org/repo/pull/42" in prompt

    def test_subsequent_pr_includes_accumulated(self):
        gen = _make_generator()
        prompt = gen._build_prompt(
            display_name="Zeus",
            tag="v1.0.0",
            pr_number=99,
            pr_title="Fix bug",
            pr_url="https://github.com/org/repo/pull/99",
            pr_body="Fixes issue",
            diff_text="diff here",
            file_contents="",
            accumulated_notes="Previous notes content",
            is_first=False,
            is_last=False,
        )
        assert "Previous notes content" in prompt
        assert "PR #99" in prompt
        assert "Merge related items" in prompt
        # Should NOT have structure guide
        assert "## Summary\nBrief overview" not in prompt

    def test_last_pr_includes_polish(self):
        gen = _make_generator()
        prompt = gen._build_prompt(
            display_name="Zeus",
            tag="v1.0.0",
            pr_number=100,
            pr_title="Last change",
            pr_url="https://github.com/org/repo/pull/100",
            pr_body="Final fix",
            diff_text="diff",
            file_contents="",
            accumulated_notes="Existing notes",
            is_first=False,
            is_last=True,
        )
        assert "LAST PR" in prompt
        assert "polish" in prompt

    def test_first_and_last_pr(self):
        """Single PR is both first and last — should get structure, not polish."""
        gen = _make_generator()
        prompt = gen._build_prompt(
            display_name="Zeus",
            tag="v1.0.0",
            pr_number=1,
            pr_title="Only PR",
            pr_url="",
            pr_body="The only change",
            diff_text="diff",
            file_contents="",
            accumulated_notes="",
            is_first=True,
            is_last=True,
        )
        # First PR path takes precedence (is_first branch returns early)
        assert "## Summary" in prompt
        assert "Generate the COMPLETE" in prompt

    def test_file_contents_omitted_when_empty(self):
        gen = _make_generator()
        prompt = gen._build_prompt(
            display_name="Zeus",
            tag="v1.0.0",
            pr_number=1,
            pr_title="Change",
            pr_url="",
            pr_body="desc",
            diff_text="diff",
            file_contents="",
            accumulated_notes="",
            is_first=True,
            is_last=False,
        )
        assert "Key files" not in prompt

    def test_file_contents_included_when_present(self):
        gen = _make_generator()
        prompt = gen._build_prompt(
            display_name="Zeus",
            tag="v1.0.0",
            pr_number=1,
            pr_title="Change",
            pr_url="",
            pr_body="desc",
            diff_text="diff",
            file_contents="=== src/app.py ===\ncode here",
            accumulated_notes="",
            is_first=True,
            is_last=False,
        )
        assert "**Key files:**" in prompt
        assert "src/app.py" in prompt


# ── ReleaseNotesGenerator.generate_for_deploy ──────────────────────────


@pytest.mark.asyncio
class TestGenerateForDeploy:
    async def test_no_changelog_config(self):
        gen = _make_generator()
        gen._config.repos = [
            MagicMock(name="Zeus", changelog=None),
        ]
        # _find_repo_config uses r.name which MagicMock sets to "Zeus"
        # but MagicMock .name is special — need to set it properly
        repo = MagicMock()
        repo.name = "Zeus"
        repo.changelog = None
        gen._config.repos = [repo]

        result = await gen.generate_for_deploy("Zeus", "v1.0.0")
        assert "No changelog config" in result

    async def test_no_previous_tag_creates_initial(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Zeus"
        repo.changelog = MagicMock(enabled=True)
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value=None)
        gen._publish_to_confluence = AsyncMock(return_value="https://confluence/page/123")

        result = await gen.generate_for_deploy("Zeus", "v1.0.0")

        gen._publish_to_confluence.assert_awaited_once()
        call_args = gen._publish_to_confluence.call_args
        assert "Initial release" in call_args.args[2]
        assert call_args.kwargs.get("release_title") == "Initial release"
        assert result == "https://confluence/page/123"

    async def test_no_commits_returns_message(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Zeus"
        repo.changelog = MagicMock(enabled=True)
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(return_value={"commits": []})

        result = await gen.generate_for_deploy("Zeus", "v1.0.0")
        assert "No commits found" in result

    async def test_compare_fails_returns_error(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Zeus"
        repo.changelog = MagicMock(enabled=True)
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(return_value=None)

        result = await gen.generate_for_deploy("Zeus", "v1.0.0")
        assert "Failed to compare" in result

    async def test_no_prs_returns_message(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Zeus"
        repo.changelog = MagicMock(enabled=True)
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(return_value={
            "commits": [{"sha": "abc123"}],
        })
        gen._github.get_prs_for_commits = AsyncMock(return_value=[])

        result = await gen.generate_for_deploy("Zeus", "v1.0.0")
        assert "No relevant PRs" in result

    async def test_happy_path_calls_analysis_and_publish(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Zeus"
        repo.changelog = MagicMock(enabled=True, apps=[])
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(return_value={
            "commits": [{"sha": "abc123"}, {"sha": "def456"}],
        })
        gen._github.get_prs_for_commits = AsyncMock(return_value=[
            {"number": 10, "title": "Add feature", "merged_at": "2025-01-01", "body": "desc"},
        ])
        gen._incremental_analysis = AsyncMock(return_value="# Final notes")
        gen._generate_release_title = AsyncMock(return_value="Add new auth feature")
        gen._publish_to_confluence = AsyncMock(return_value="https://confluence/page/999")

        result = await gen.generate_for_deploy("Zeus", "v1.0.0")

        gen._incremental_analysis.assert_awaited_once()
        gen._generate_release_title.assert_awaited_once_with("# Final notes", "Zeus")
        gen._publish_to_confluence.assert_awaited_once_with(
            "Zeus", "v1.0.0", "# Final notes", "Add new auth feature",
        )
        assert result == "https://confluence/page/999"

    async def test_monorepo_filters_prs_by_app(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "UI Monorepo"
        app_config = MagicMock()
        app_config.name = "Athena"
        app_config.staging_workflow = "athena-promote-staging.yaml"
        repo.changelog = MagicMock(enabled=True, apps=[app_config], staging_workflow="")
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(return_value={
            "commits": [{"sha": "aaa"}],
        })
        prs = [
            {"number": 1, "title": "PR 1", "merged_at": "2025-01-01", "body": ""},
            {"number": 2, "title": "PR 2", "merged_at": "2025-01-02", "body": ""},
        ]
        gen._github.get_prs_for_commits = AsyncMock(return_value=prs)
        gen._filter_prs_for_app = AsyncMock(return_value=[prs[0]])
        gen._incremental_analysis = AsyncMock(return_value="notes")
        gen._generate_release_title = AsyncMock(return_value="title")
        gen._publish_to_confluence = AsyncMock(return_value="url")

        await gen.generate_for_deploy("UI Monorepo", "v2.0.0", app_name="Athena")

        gen._filter_prs_for_app.assert_awaited_once_with("UI Monorepo", "Athena", prs)
        # Only 1 PR after filtering
        analysis_call = gen._incremental_analysis.call_args
        assert len(analysis_call.args[3]) == 1

    async def test_caps_prs_at_max(self):
        gen = _make_generator()
        repo = MagicMock()
        repo.name = "Zeus"
        repo.changelog = MagicMock(enabled=True, apps=[])
        gen._config.repos = [repo]
        gen._github.get_previous_tag = AsyncMock(return_value="v0.9.0")
        gen._github.compare_tags = AsyncMock(return_value={
            "commits": [{"sha": f"sha{i}"} for i in range(50)],
        })
        # Return 35 PRs (over the cap of 30)
        gen._github.get_prs_for_commits = AsyncMock(return_value=[
            {"number": i, "title": f"PR {i}", "merged_at": f"2025-01-{i:02d}", "body": ""}
            for i in range(1, 36)
        ])
        gen._incremental_analysis = AsyncMock(return_value="notes")
        gen._generate_release_title = AsyncMock(return_value="title")
        gen._publish_to_confluence = AsyncMock(return_value="url")

        await gen.generate_for_deploy("Zeus", "v1.0.0")

        # Should be capped at 30
        analysis_prs = gen._incremental_analysis.call_args.args[3]
        assert len(analysis_prs) == 30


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
        # New entry should come before old one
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
        # Newest first
        assert html.index("2025-06-15") < html.index("2025-06-14") < html.index("2025-06-13")
