"""AI-powered release notes generation for staging deployments."""

from __future__ import annotations

import asyncio
import fnmatch
import json
import logging
import re
from datetime import date
from typing import Any

import anthropic

from strike.cost_tracker import CostTracker, TrackedAnthropic
from strike.services.changelog_tools import (
    CHANGELOG_TOOL_SCHEMAS,
    ChangelogToolDispatcher,
)
from strike.services.confluence_client import ConfluenceClient
from strike.services.github_client import GitHubClient
from strike.tools import ToolDispatcher
from strike.utils.config import (
    ChangelogAppConfig,
    ChangelogConfig,
    RepoConfig,
    Settings,
)

log = logging.getLogger("strike.release_notes")

MAX_PRS_TO_PROCESS = 30
_TRIAGE_CHUNK_SIZE = 20


def _classify_pr_files(
    filenames: list[str],
    app_paths: list[str],
    all_app_paths: dict[str, list[str]],
    app_name: str,
) -> tuple[bool, bool, bool]:
    """Classify a PR's files relative to *app_name*.

    Returns (touches_this_app, touches_other_app, has_shared_files).
    A file is "shared" if it matches no app's paths.
    """
    touches_this = False
    touches_other = False
    has_shared = False

    for fname in filenames:
        matched_this = any(fnmatch.fnmatch(fname, p) for p in app_paths)
        matched_any_other = any(
            any(fnmatch.fnmatch(fname, p) for p in paths)
            for name, paths in all_app_paths.items()
            if name != app_name
        )
        if matched_this:
            touches_this = True
        elif matched_any_other:
            touches_other = True
        else:
            has_shared = True

    return touches_this, touches_other, has_shared


def _build_index_html(
    existing_html: str, entry_date: str, title: str, url: str, tag: str,
) -> str:
    """Build a date-grouped index page in Confluence storage HTML."""
    new_li = f'<li><a href="{url}">{title}</a> — {tag}</li>'

    pattern = re.compile(
        r"<h2>(\d{4}-\d{2}-\d{2})</h2>\s*<ul>(.*?)</ul>",
        re.DOTALL,
    )
    sections: dict[str, list[str]] = {}
    for m in pattern.finditer(existing_html):
        d = m.group(1)
        items = re.findall(r"<li>.*?</li>", m.group(2), re.DOTALL)
        sections[d] = items

    if entry_date in sections:
        sections[entry_date].insert(0, new_li)
    else:
        sections[entry_date] = [new_li]

    parts: list[str] = []
    for d in sorted(sections, reverse=True):
        items_html = "\n".join(sections[d])
        parts.append(f"<h2>{d}</h2>\n<ul>\n{items_html}\n</ul>")

    return "\n".join(parts)


class ReleaseNotesGenerator:
    """Orchestrates AI-powered release notes for staging deployments."""

    def __init__(
        self,
        config: Settings,
        github_client: GitHubClient,
        confluence_client: ConfluenceClient,
        agent_dispatcher: ToolDispatcher | None = None,
    ) -> None:
        self._config = config
        self._github = github_client
        self._confluence = confluence_client
        self._agent_dispatcher = agent_dispatcher

    def _find_repo_config(self, repo_name: str) -> RepoConfig | None:
        for r in self._config.repos:
            if r.name == repo_name:
                return r
        return None

    def _resolve_app_config(
        self, repo_config: RepoConfig, app_name: str | None,
    ) -> ChangelogAppConfig | ChangelogConfig:
        """Return the app-level config if it exists, else the repo-level changelog config."""
        if app_name and repo_config.changelog:
            for a in repo_config.changelog.apps:
                if a.name == app_name:
                    return a
        return repo_config.changelog  # type: ignore[return-value]

    async def generate_for_deploy(
        self, repo_name: str, tag: str, app_name: str | None = None,
    ) -> str:
        """Main entry point. Returns Confluence page URL or error message."""
        display_name = app_name or repo_name
        log.info("Generating release notes for %s %s", display_name, tag)

        repo_config = self._find_repo_config(repo_name)
        if not repo_config or not repo_config.changelog:
            return f"No changelog config found for repo '{repo_name}'"

        # Find previous tag
        prev_tag = await self._github.get_previous_tag(repo_name, tag)
        if not prev_tag:
            log.info("No previous tag found for %s — creating initial release note", tag)
            return await self._publish_to_confluence(
                display_name, tag, f"<h1>{display_name} {tag} Staging Release</h1><p>Initial release.</p>",
                release_title="Initial release",
            )

        # Get commits between tags
        comparison = await self._github.compare_tags(repo_name, prev_tag, tag)
        if not comparison:
            return f"Failed to compare tags {prev_tag}...{tag}"

        commits = comparison.get("commits", [])
        if not commits:
            return f"No commits found between {prev_tag} and {tag}"

        shas = [c["sha"] for c in commits]
        log.info("Found %d commits between %s and %s", len(shas), prev_tag, tag)

        # Map commits to PRs
        prs = await self._github.get_prs_for_commits(repo_name, shas)
        log.info("Mapped to %d merged PRs", len(prs))

        # For monorepo apps, filter PRs by file paths
        if app_name:
            prs = await self._filter_prs_for_app(repo_name, app_name, prs)
            log.info("After path filtering for %s: %d PRs", app_name, len(prs))

        if not prs:
            return f"No relevant PRs found between {prev_tag} and {tag} for {display_name}"

        # Cap PRs
        if len(prs) > MAX_PRS_TO_PROCESS:
            log.warning("Capping PRs from %d to %d", len(prs), MAX_PRS_TO_PROCESS)
            prs = prs[:MAX_PRS_TO_PROCESS]

        # Sort PRs chronologically (by merged_at)
        prs.sort(key=lambda p: p.get("merged_at", ""))

        # Set up cost tracking for this operation
        tracker = CostTracker(f"release_notes:{display_name}:{tag}")
        client = TrackedAnthropic(
            api_key=self._config.anthropic_api_key,
            tracker=tracker,
            model_pricing=self._config.model_pricing,
        )

        # Phase 1: Triage with Haiku
        app_config = self._resolve_app_config(repo_config, app_name)
        triage_results = await self._triage_prs(prs, client, tracker)

        # Phase 2: Agentic generation with Sonnet
        final_notes = await self._agentic_generation(
            repo_name=repo_name,
            display_name=display_name,
            tag=tag,
            prs=prs,
            triage_results=triage_results,
            app_config=app_config,
            client=client,
            tracker=tracker,
        )

        # Generate AI title from the notes
        release_title = await self._generate_release_title(
            final_notes, display_name, client, tracker,
        )

        tracker.log_summary()

        # Publish to Confluence
        url = await self._publish_to_confluence(display_name, tag, final_notes, release_title)
        return url

    # ── PR filtering (monorepo) ──────────────────────────────────────

    def _get_app_paths(self, repo_name: str, app_name: str) -> list[str]:
        """Get the configured file-path globs for a monorepo app."""
        repo_config = self._find_repo_config(repo_name)
        if not repo_config or not repo_config.changelog:
            return []
        for a in repo_config.changelog.apps:
            if a.name == app_name:
                return a.paths
        return []

    def _get_all_app_paths(self, repo_name: str) -> dict[str, list[str]]:
        """Return {app_name: paths} for every app in the repo's changelog config."""
        repo_config = self._find_repo_config(repo_name)
        if not repo_config or not repo_config.changelog:
            return {}
        return {a.name: a.paths for a in repo_config.changelog.apps if a.paths}

    async def _filter_prs_for_app(
        self, repo_name: str, app_name: str, prs: list[dict],
    ) -> list[dict]:
        """Filter PRs to only those relevant to *app_name* using three-way classification."""
        app_paths = self._get_app_paths(repo_name, app_name)
        if not app_paths:
            log.warning("No paths configured for app %s — returning all PRs unfiltered", app_name)
            return prs

        all_app_paths = self._get_all_app_paths(repo_name)

        filtered = []
        for pr in prs:
            pr_files = await self._github.get_pr_files_list(repo_name, pr["number"])
            filenames = [f["filename"] for f in pr_files]
            touches_this, touches_other, _ = _classify_pr_files(
                filenames, app_paths, all_app_paths, app_name,
            )
            if touches_this:
                filtered.append(pr)
            elif not touches_other:
                # Shared-only PR (no app-specific files) — include for all apps
                filtered.append(pr)
            # else: touches another app but not this one — exclude
        return filtered

    # ── Phase 1: Triage ──────────────────────────────────────────────

    async def _triage_prs(
        self, prs: list[dict], client: TrackedAnthropic, tracker: CostTracker,
    ) -> list[dict[str, Any]]:
        """Categorize PRs using Haiku in parallel chunks."""
        tracker.set_phase("triage")
        chunks = [
            prs[i : i + _TRIAGE_CHUNK_SIZE]
            for i in range(0, len(prs), _TRIAGE_CHUNK_SIZE)
        ]
        results = await asyncio.gather(
            *(self._triage_chunk(chunk, client) for chunk in chunks),
            return_exceptions=True,
        )

        all_triage: list[dict[str, Any]] = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                log.warning("Triage chunk %d failed: %s — using fallback", i, result)
                all_triage.extend(self._triage_fallback(chunks[i]))
            else:
                all_triage.extend(result)

        return all_triage

    async def _triage_chunk(
        self, prs: list[dict], client: TrackedAnthropic,
    ) -> list[dict[str, Any]]:
        """Send a chunk of PRs to Haiku for categorization."""
        pr_summaries = []
        for pr in prs:
            pr_summaries.append(
                f"PR #{pr['number']}: {pr.get('title', '')}\n"
                f"Description: {pr.get('body') or ''}"
            )

        prompt = (
            "Categorize each PR below. Return a JSON array with one object per PR:\n"
            '{"pr_number": <int>, "category": "<string>", "summary": "<one-line>", "needs_deeper_analysis": <bool>}\n\n'
            "Categories: new_feature, improvement, bug_fix, technical, documentation, dependency\n\n"
            "Set needs_deeper_analysis=true if:\n"
            "- The title/description is vague or unclear\n"
            "- It seems like a large change\n"
            "- It touches security, auth, payments, or data models\n"
            "- You can't confidently summarize it from the title+description alone\n\n"
            "Return ONLY the JSON array, no markdown fences.\n\n"
            + "\n\n---\n\n".join(pr_summaries)
        )

        response = await client.messages.create(
            model=self._config.changelog_triage_model,
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}],
        )
        text = response.content[0].text.strip()

        # Strip markdown fences if present
        if text.startswith("```"):
            text = re.sub(r"^```\w*\n?", "", text)
            text = re.sub(r"\n?```$", "", text)

        return json.loads(text)

    @staticmethod
    def _triage_fallback(prs: list[dict]) -> list[dict[str, Any]]:
        """Fallback triage when Haiku fails — mark everything for deeper analysis."""
        return [
            {
                "pr_number": pr["number"],
                "category": "unknown",
                "summary": pr.get("title", ""),
                "needs_deeper_analysis": True,
            }
            for pr in prs
        ]

    # ── Phase 2: Agentic generation ──────────────────────────────────

    async def _agentic_generation(
        self,
        *,
        repo_name: str,
        display_name: str,
        tag: str,
        prs: list[dict],
        triage_results: list[dict[str, Any]],
        app_config: ChangelogAppConfig | ChangelogConfig,
        client: TrackedAnthropic,
        tracker: CostTracker,
    ) -> str:
        """Run the Sonnet agent loop with tools to generate release notes."""
        tracker.set_phase("generation")
        # Compute path context for monorepo filtering
        app_paths = self._get_app_paths(repo_name, display_name)
        all_app_paths = self._get_all_app_paths(repo_name)

        # Build tool dispatcher
        changelog_dispatcher = ChangelogToolDispatcher(
            github_client=self._github,
            repo_name=repo_name,
            config=self._config,
            agent_dispatcher=self._agent_dispatcher,
            parent_tracker=tracker,
            app_paths=app_paths,
            all_app_paths=all_app_paths,
        ) if self._agent_dispatcher else None

        system = self._build_system_prompt(app_config)
        user_msg = self._build_user_message(display_name, tag, prs, triage_results)

        messages: list[dict[str, Any]] = [{"role": "user", "content": user_msg}]
        tools = CHANGELOG_TOOL_SCHEMAS if changelog_dispatcher else []
        max_rounds = self._config.changelog_max_tool_rounds

        for round_num in range(1, max_rounds + 1):
            log.info("Changelog agent round %d/%d", round_num, max_rounds)

            response = await client.messages.create(
                model=self._config.changelog_model,
                max_tokens=8192,
                system=system,
                tools=tools if tools else anthropic.NOT_GIVEN,
                messages=messages,
            )

            if response.stop_reason == "end_turn":
                return self._extract_text(response)

            if response.stop_reason == "tool_use" and changelog_dispatcher:
                messages.append({"role": "assistant", "content": response.content})

                tool_blocks = [b for b in response.content if b.type == "tool_use"]
                for b in tool_blocks:
                    log.info("Changelog tool call: %s(%s)", b.name, b.input)

                results = await asyncio.gather(
                    *(changelog_dispatcher.dispatch(b.name, b.input) for b in tool_blocks)
                )

                tool_results = [
                    {
                        "type": "tool_result",
                        "tool_use_id": b.id,
                        "content": result,
                    }
                    for b, result in zip(tool_blocks, results)
                ]
                messages.append({"role": "user", "content": tool_results})
                continue

            # Unexpected stop or no dispatcher
            return self._extract_text(response)

        # Hit max rounds — force a final answer without tools
        log.warning("Changelog agent hit max rounds (%d) — wrapping up", max_rounds)
        messages.append({
            "role": "user",
            "content": (
                "You have used all your tool rounds. Write the COMPLETE release notes "
                "now based on everything you have gathered so far. Do NOT call any tools. "
                "Start directly with <h1>Summary</h1> — no preamble."
            ),
        })
        wrap_up = await client.messages.create(
            model=self._config.changelog_model,
            max_tokens=8192,
            system=system,
            messages=messages,
        )
        return self._extract_text(wrap_up)

    def _build_system_prompt(
        self, app_config: ChangelogAppConfig | ChangelogConfig,
    ) -> str:
        """Build the system prompt for the changelog Sonnet agent."""
        # Determine testing mode
        in_depth = False
        staging_url = ""
        if isinstance(app_config, ChangelogAppConfig):
            in_depth = app_config.in_depth_testing
            staging_url = app_config.staging_url
        elif isinstance(app_config, ChangelogConfig):
            in_depth = app_config.in_depth_testing
            staging_url = app_config.staging_url

        testing_section = ""
        if in_depth and staging_url:
            testing_section = (
                "\n\n## IMPORTANT: In-Depth Testing Instructions\n"
                f"The staging URL is: {staging_url}\n"
                "For the Testing Guide section, provide DETAILED step-by-step testing instructions:\n"
                "- Exact URLs/pages to navigate to (use the staging URL as base)\n"
                "- Specific screens, buttons, fields to interact with\n"
                "- Step-by-step flows (e.g., '1. Go to /settings, 2. Click Edit Profile, 3. ...')\n"
                "- Mark fields/steps as [Required] or [Optional]\n"
                "- Include edge cases (empty state, error state, boundary values)\n"
                "- Include both happy path and error path testing\n"
                "- Group tests by feature/PR when possible"
            )

        return (
            "You are a release notes generator for staging deployments. "
            "Your audience is QA testers, product managers, and engineers.\n\n"
            "## CRITICAL Formatting Rules\n"
            "- Output ONLY Confluence storage-format HTML. No markdown.\n"
            "- Do NOT wrap output in <html> or <body> tags — just the content.\n"
            "- Do NOT include a title heading — the Confluence page title already serves as the title.\n"
            "- Your VERY FIRST character must be `<h1>`. No text, no preamble, no commentary before or after the HTML.\n"
            "- Use <h1> for top-level sections, <h2> for subsections, <h3> for sub-subsections.\n"
            "- Use <ul><li> for lists, <strong> for bold, <em> for italic, <code> for inline code.\n"
            "- Use <a href=\"\"> for links, <hr /> for dividers, <p> for paragraphs.\n\n"
            "Example snippet:\n"
            "<h1>Summary</h1>\n"
            "<p>This release adds <strong>OAuth2 login</strong> and fixes a caching bug.</p>\n"
            "<h1>New Features</h1>\n"
            "<ul>\n"
            "<li><strong>OAuth2 Login</strong> — Users can now sign in via Google. "
            "(<a href=\"https://github.com/org/repo/pull/42\">#42</a>)</li>\n"
            "</ul>\n\n"
            "## Document Structure\n"
            "Use these sections (only include sections with content):\n"
            "- Summary: Brief overview of what changed in this release\n"
            "- Breaking Changes: Any changes that break existing behavior\n"
            "- New Features: New functionality added\n"
            "- Improvements: Enhancements to existing features\n"
            "- Bug Fixes: Bugs that were fixed\n"
            "- Technical Changes: Refactors, dependency updates, infrastructure\n"
            "- Testing Guide: What QA should focus on testing\n"
            "- Related PRs: List of PRs included with links\n\n"
            "## Tools\n"
            "You have access to tools:\n"
            "- **fetch_pr_diff(pr_number)**: Get the full diff for a PR. Use this when "
            "the triage flagged needs_deeper_analysis=true or when the summary is unclear.\n"
            "- **call_strike_agent(prompt)**: Search the codebase to understand impact. "
            "Use sparingly — only when you need to understand how a feature works.\n\n"
            "## Strategy\n"
            "1. Read all PR data and triage results provided in the user message\n"
            "2. For PRs flagged with needs_deeper_analysis=true, fetch their diffs\n"
            "3. For complex or unclear changes, use call_strike_agent to explore\n"
            "4. Write comprehensive release notes based on everything gathered\n"
            "5. Be specific about WHAT changed and HOW to test it\n"
            "6. Merge related PRs into coherent feature descriptions"
            + testing_section
        )

    @staticmethod
    def _build_user_message(
        display_name: str,
        tag: str,
        prs: list[dict],
        triage_results: list[dict[str, Any]],
    ) -> str:
        """Build the initial user message with all PR data + triage results."""
        # Build triage lookup
        triage_by_pr: dict[int, dict] = {
            t["pr_number"]: t for t in triage_results
        }

        lines = [
            f"Generate release notes for **{display_name} {tag}** staging deployment.\n",
            f"This release contains {len(prs)} PRs:\n",
        ]

        for pr in prs:
            pr_num = pr["number"]
            triage = triage_by_pr.get(pr_num, {})
            category = triage.get("category", "unknown")
            summary = triage.get("summary", "")
            needs_analysis = triage.get("needs_deeper_analysis", False)

            lines.append(
                f"### PR #{pr_num}: {pr.get('title', '')}\n"
                f"- **URL**: {pr.get('html_url', '')}\n"
                f"- **Category**: {category}\n"
                f"- **Triage summary**: {summary}\n"
                f"- **Needs deeper analysis**: {needs_analysis}\n"
                f"- **Description**: {pr.get('body') or 'No description'}\n"
            )

        lines.append(
            "\nReview the above PRs and generate comprehensive release notes. "
            "Use fetch_pr_diff for PRs that need deeper analysis."
        )
        return "\n".join(lines)

    @staticmethod
    def _extract_text(response: Any) -> str:
        parts = []
        for block in response.content:
            if hasattr(block, "text"):
                parts.append(block.text)
        text = "\n".join(parts) if parts else ""
        # Strip any preamble the LLM emitted before the first HTML tag
        idx = text.find("<h1>")
        if idx > 0:
            text = text[idx:]
        return text

    # ── Shared helpers ───────────────────────────────────────────────

    async def _generate_release_title(
        self,
        notes_html: str,
        display_name: str,
        client: TrackedAnthropic,
        tracker: CostTracker,
    ) -> str:
        """Use Claude to produce a short descriptive title from the release notes."""
        tracker.set_phase("title")
        try:
            response = await client.messages.create(
                model=self._config.changelog_model,
                max_tokens=100,
                messages=[{
                    "role": "user",
                    "content": (
                        "Below are release notes for a staging deployment. "
                        "Write a concise 5-10 word title that summarizes the main changes. "
                        "Return ONLY the title text, no quotes or extra formatting.\n\n"
                        f"{notes_html[:3000]}"
                    ),
                }],
            )
            title = response.content[0].text.strip().strip('"\'').replace("\n", " ")
            return title[:200]
        except Exception:
            log.exception("Failed to generate release title — using fallback")
            return f"{display_name} release"

    async def _publish_to_confluence(
        self, display_name: str, tag: str, notes_html: str, release_title: str = "",
    ) -> str:
        """Publish notes to Confluence. Returns page URL or error message."""
        parent_id = self._config.confluence_changelog_parent_id
        if not parent_id:
            return "Error: confluence_changelog_parent_id not configured"

        space_key = await self._get_space_key(parent_id)
        if not space_key:
            return "Error: could not determine Confluence space key from parent page"

        release_title = release_title or f"{display_name} {tag} Staging Release"

        # Ensure the app's summary/subfolder page exists under the main Changelog parent.
        # This MUST happen before creating the release page so it nests correctly.
        summary_title = f"{display_name} Changelog"
        summary_page = await self._confluence.find_page_by_title(space_key, summary_title)
        if not summary_page:
            new_summary = await self._confluence.create_page(
                space_key, summary_title, "", parent_page_id=parent_id,
            )
            if not new_summary:
                return f"Error: failed to create summary page '{summary_title}'"
            summary_page_id = new_summary["id"]
            log.info("Created summary page: %s (id: %s)", summary_title, summary_page_id)
        else:
            summary_page_id = summary_page["id"]

        # Create or update the release page under the app's subfolder
        body_html = notes_html
        existing = await self._confluence.find_page_by_title(space_key, release_title)
        if existing:
            version = existing.get("version", {}).get("number", 1)
            result = await self._confluence.update_page(
                existing["id"], release_title, body_html, version + 1,
            )
            if not result:
                return f"Error: failed to update existing page '{release_title}'"
            page_id = existing["id"]
            log.info("Updated existing release page: %s", release_title)
        else:
            result = await self._confluence.create_page(
                space_key, release_title, body_html, parent_page_id=summary_page_id,
            )
            if not result:
                return f"Error: failed to create release page '{release_title}'"
            page_id = result["id"]
            log.info("Created release page: %s (id: %s)", release_title, page_id)

        # Update the summary/index page with a link to this release
        base_url = self._config.confluence_base_url.rstrip("/")
        release_url = f"{base_url}/spaces/{space_key}/pages/{page_id}/{release_title.replace(' ', '+')}"

        today = date.today().isoformat()
        full_page = await self._confluence.get_page_with_body(summary_page_id)
        existing_html = (
            full_page.get("body", {}).get("storage", {}).get("value", "")
            if full_page else ""
        )
        index_html = _build_index_html(existing_html, today, release_title, release_url, tag)
        version = full_page.get("version", {}).get("number", 1) if full_page else 1
        await self._confluence.update_page(
            summary_page_id, summary_title, index_html, version + 1,
        )
        log.info("Updated index page: %s", summary_title)

        return release_url

    async def _get_space_key(self, page_id: str) -> str | None:
        """Get the space key for a page."""
        page = await self._confluence.get_page_with_body(page_id)
        if not page:
            return None
        return page.get("space", {}).get("key")
