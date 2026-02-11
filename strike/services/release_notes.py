"""AI-powered release notes generation for staging deployments."""

from __future__ import annotations

import fnmatch
import logging
import re
import shutil
from datetime import date
from pathlib import Path

import anthropic

from strike.services.confluence_client import ConfluenceClient
from strike.services.github_client import GitHubClient
from strike.utils.config import ROOT_DIR, RepoConfig, Settings

log = logging.getLogger("strike.release_notes")

MAX_DIFF_CHARS_PER_PR = 12_000
MAX_FILE_CONTENT_CHARS = 8_000
MAX_ACCUMULATED_NOTES_CHARS = 15_000
MAX_PRS_TO_PROCESS = 30

RELEASE_NOTES_DIR = ROOT_DIR / "release_notes"

# Files to prioritise when reading changed files for context
_LOW_PRIORITY_PATTERNS = {
    "*.test.*", "*.spec.*", "*_test.*", "test_*",
    "*.config.*", "*.json", "*.yaml", "*.yml",
    "*.lock", "*.md", "*.txt",
}


def _is_low_priority(filename: str) -> bool:
    base = filename.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(base, p) for p in _LOW_PRIORITY_PATTERNS)


def _markdown_to_confluence_html(md: str) -> str:
    """Convert markdown to Confluence storage-format HTML (lightweight)."""
    html_lines: list[str] = []
    in_list = False
    in_code_block = False

    for line in md.split("\n"):
        # Code blocks
        if line.strip().startswith("```"):
            if in_code_block:
                html_lines.append("</ac:plain-text-body></ac:structured-macro>")
                in_code_block = False
            else:
                lang = line.strip().removeprefix("```").strip() or "text"
                html_lines.append(
                    f'<ac:structured-macro ac:name="code">'
                    f'<ac:parameter ac:name="language">{lang}</ac:parameter>'
                    f"<ac:plain-text-body><![CDATA["
                )
                in_code_block = True
            continue

        if in_code_block:
            html_lines.append(line)
            continue

        stripped = line.strip()

        # Close list if needed
        if in_list and not stripped.startswith(("- ", "* ", "• ")):
            html_lines.append("</ul>")
            in_list = False

        # Headings
        if m := re.match(r"^(#{1,6})\s+(.+)$", stripped):
            level = len(m.group(1))
            text = _inline_md(m.group(2))
            html_lines.append(f"<h{level}>{text}</h{level}>")
        # List items
        elif stripped.startswith(("- ", "* ", "• ")):
            if not in_list:
                html_lines.append("<ul>")
                in_list = True
            text = _inline_md(stripped.lstrip("-*• ").strip())
            html_lines.append(f"<li>{text}</li>")
        # Horizontal rule
        elif stripped in ("---", "***", "___"):
            html_lines.append("<hr />")
        # Empty line → paragraph break
        elif not stripped:
            html_lines.append("<p />")
        else:
            html_lines.append(f"<p>{_inline_md(stripped)}</p>")

    if in_list:
        html_lines.append("</ul>")
    if in_code_block:
        html_lines.append("]]></ac:plain-text-body></ac:structured-macro>")

    return "\n".join(html_lines)


def _inline_md(text: str) -> str:
    """Convert inline markdown (bold, italic, code, links) to HTML."""
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\*(.+?)\*", r"<em>\1</em>", text)
    text = re.sub(r"`(.+?)`", r"<code>\1</code>", text)
    text = re.sub(r"\[(.+?)\]\((.+?)\)", r'<a href="\2">\1</a>', text)
    return text


def _build_index_html(
    existing_html: str, entry_date: str, title: str, url: str, tag: str,
) -> str:
    """Build a date-grouped index page in Confluence storage HTML.

    Parses the controlled format ``<h2>DATE</h2><ul><li>…</li></ul>`` and
    inserts a new entry.  Dates are sorted descending (newest first), and
    new items within a date group are prepended so the latest deploy appears
    on top.

    If *existing_html* doesn't match the expected format (e.g. old static
    text), it is discarded and a fresh index is started.
    """
    new_li = f'<li><a href="{url}">{title}</a> — {tag}</li>'

    # Parse existing date sections
    pattern = re.compile(
        r"<h2>(\d{4}-\d{2}-\d{2})</h2>\s*<ul>(.*?)</ul>",
        re.DOTALL,
    )
    sections: dict[str, list[str]] = {}
    for m in pattern.finditer(existing_html):
        d = m.group(1)
        items = re.findall(r"<li>.*?</li>", m.group(2), re.DOTALL)
        sections[d] = items

    # Insert the new entry
    if entry_date in sections:
        sections[entry_date].insert(0, new_li)
    else:
        sections[entry_date] = [new_li]

    # Rebuild HTML sorted by date descending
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
    ) -> None:
        self._config = config
        self._github = github_client
        self._confluence = confluence_client
        self._anthropic = anthropic.AsyncAnthropic(api_key=config.anthropic_api_key)
        self._workflow_paths_cache: dict[str, list[str]] = {}

    def _find_repo_config(self, repo_name: str) -> RepoConfig | None:
        for r in self._config.repos:
            if r.name == repo_name:
                return r
        return None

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
                display_name, tag, f"# {display_name} {tag} Staging Release\n\nInitial release.",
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

        # Run incremental analysis
        final_notes = await self._incremental_analysis(repo_name, display_name, tag, prs)

        # Generate AI title from the notes
        release_title = await self._generate_release_title(final_notes, display_name)

        # Publish to Confluence
        url = await self._publish_to_confluence(display_name, tag, final_notes, release_title)
        return url

    async def _filter_prs_for_app(
        self, repo_name: str, app_name: str, prs: list[dict],
    ) -> list[dict]:
        """Filter PRs to only those touching the app's file paths (for monorepos)."""
        paths = await self._get_app_paths(repo_name, app_name)
        if not paths:
            log.warning("No paths found for app %s — returning all PRs unfiltered", app_name)
            return prs

        filtered = []
        for pr in prs:
            pr_files = await self._github.get_pr_files_list(repo_name, pr["number"])
            for f in pr_files:
                if any(fnmatch.fnmatch(f["filename"], p) for p in paths):
                    filtered.append(pr)
                    break
        return filtered

    async def _get_app_paths(self, repo_name: str, app_name: str) -> list[str]:
        """Get the file paths for a monorepo app from its PR workflow file."""
        cache_key = f"{repo_name}:{app_name}"
        if cache_key in self._workflow_paths_cache:
            return self._workflow_paths_cache[cache_key]

        repo_config = self._find_repo_config(repo_name)
        if not repo_config or not repo_config.changelog:
            return []

        # Find the app config to get its staging_workflow
        app_config = None
        for a in repo_config.changelog.apps:
            if a.name == app_name:
                app_config = a
                break
        if not app_config:
            return []

        # Convention: replace '-promote-staging' with '-pr' to get PR workflow filename
        pr_workflow = re.sub(
            r"-promote-staging\.(ya?ml)$", r"-pr.\1", app_config.staging_workflow,
        )
        paths = await self._github.get_workflow_file_paths(repo_name, pr_workflow)
        self._workflow_paths_cache[cache_key] = paths
        log.info("Resolved paths for %s/%s from %s: %d patterns", repo_name, app_name, pr_workflow, len(paths))
        return paths

    async def _incremental_analysis(
        self, repo_name: str, display_name: str, tag: str, prs: list[dict],
    ) -> str:
        """Process PRs one-by-one, accumulating notes on disk."""
        run_dir = RELEASE_NOTES_DIR / f"{display_name}_{tag}".replace(" ", "_")
        run_dir.mkdir(parents=True, exist_ok=True)

        accumulated_notes = ""
        last_file: Path | None = None

        for i, pr in enumerate(prs):
            pr_number = pr["number"]
            pr_title = pr.get("title", "")
            is_last = i == len(prs) - 1

            log.info("Processing PR #%d (%d/%d): %s", pr_number, i + 1, len(prs), pr_title)

            # Read latest accumulated notes from disk (for crash recovery)
            if last_file and last_file.exists():
                accumulated_notes = last_file.read_text()

            # Get PR diff
            diff_text = await self._get_pr_diff_text(repo_name, pr_number)

            # Read key changed files for deeper context
            file_contents = await self._get_key_file_contents(repo_name, pr_number, tag)

            # Build prompt
            prompt = self._build_prompt(
                display_name=display_name,
                tag=tag,
                pr_number=pr_number,
                pr_title=pr_title,
                pr_url=pr.get("html_url", ""),
                pr_body=pr.get("body") or "",
                diff_text=diff_text,
                file_contents=file_contents,
                accumulated_notes=accumulated_notes,
                is_first=i == 0,
                is_last=is_last,
            )

            # Call Claude
            try:
                response = await self._anthropic.messages.create(
                    model=self._config.changelog_model,
                    max_tokens=4096,
                    messages=[{"role": "user", "content": prompt}],
                )
                new_notes = response.content[0].text
            except Exception:
                log.exception("Claude API failed for PR #%d — skipping", pr_number)
                continue

            # Auto-summarize if too long
            if len(new_notes) > MAX_ACCUMULATED_NOTES_CHARS:
                new_notes = await self._condense_notes(new_notes, display_name, tag)

            # Write to disk
            note_file = run_dir / f"change_notes_PR_{pr_number}.md"
            note_file.write_text(new_notes)
            accumulated_notes = new_notes
            last_file = note_file

        # Write final polished version
        final_file = run_dir / f"final_note_{tag}.md"
        final_file.write_text(accumulated_notes)

        # Clean up run directory after we're done (Confluence is the permanent record)
        try:
            shutil.rmtree(run_dir)
        except Exception:
            log.warning("Failed to clean up %s", run_dir)

        return accumulated_notes

    async def _get_pr_diff_text(self, repo_name: str, pr_number: int) -> str:
        """Get truncated diff text for a PR."""
        files = await self._github.get_pr_files_list(repo_name, pr_number)
        lines = []
        total = 0
        for f in files:
            patch = f.get("patch", "")
            if not patch:
                continue
            entry = f"--- {f['filename']} ({f.get('status', '?')}, +{f.get('additions', 0)}/−{f.get('deletions', 0)})\n{patch}"
            total += len(entry)
            if total > MAX_DIFF_CHARS_PER_PR:
                lines.append("... (diff truncated)")
                break
            lines.append(entry)
        return "\n\n".join(lines) if lines else "(no diff available)"

    async def _get_key_file_contents(
        self, repo_name: str, pr_number: int, ref: str,
    ) -> str:
        """Read up to 5 key changed files for deeper context."""
        files = await self._github.get_pr_files_list(repo_name, pr_number)
        if not files:
            return ""

        # Sort: high-priority (non-test, non-config) first
        sorted_files = sorted(files, key=lambda f: _is_low_priority(f["filename"]))
        selected = sorted_files[:5]

        contents: list[str] = []
        total_chars = 0
        for f in selected:
            if total_chars >= MAX_FILE_CONTENT_CHARS:
                break
            text = await self._github.get_file_content_at_ref(repo_name, f["filename"], ref)
            if not text:
                continue
            remaining = MAX_FILE_CONTENT_CHARS - total_chars
            if len(text) > remaining:
                text = text[:remaining] + "\n... (file truncated)"
            contents.append(f"=== {f['filename']} ===\n{text}")
            total_chars += len(text)

        return "\n\n".join(contents)

    def _build_prompt(
        self,
        *,
        display_name: str,
        tag: str,
        pr_number: int,
        pr_title: str,
        pr_url: str,
        pr_body: str,
        diff_text: str,
        file_contents: str,
        accumulated_notes: str,
        is_first: bool,
        is_last: bool,
    ) -> str:
        sections_guide = (
            "## Summary\nBrief overview of what changed in this release.\n\n"
            "## New Features\nNew functionality added.\n\n"
            "## Improvements\nEnhancements to existing features (include before/after context where helpful).\n\n"
            "## Bug Fixes\nBugs that were fixed.\n\n"
            "## Technical Changes\nRefactors, dependency updates, infrastructure changes.\n\n"
            "## Testing Guide\nWhat QA should focus on testing — specific flows, edge cases, regression areas.\n\n"
            "## Related PRs\nList of PRs included with links."
        )

        if is_first:
            return (
                f"You are generating release notes for **{display_name} {tag}** staging deployment.\n\n"
                f"Your audience is QA testers, product managers, and engineers. "
                f"Be specific about WHAT changed and HOW to test it. Avoid vague descriptions.\n\n"
                f"Use this document structure:\n{sections_guide}\n\n"
                f"---\n\n"
                f"### PR #{pr_number}: {pr_title}\n"
                + (f"**URL:** {pr_url}\n" if pr_url else "")
                + f"**Description:** {pr_body[:1000]}\n\n"
                f"**Diff:**\n```\n{diff_text}\n```\n\n"
                + (f"**Key files:**\n{file_contents}\n\n" if file_contents else "")
                + f"Generate the COMPLETE release notes document with all sections. "
                f"Only include sections that have content."
            )

        polish_note = ""
        if is_last:
            polish_note = (
                "\n\nThis is the LAST PR. After incorporating it, polish the entire document: "
                "ensure consistency, remove duplicates, improve flow, and make the Testing Guide comprehensive."
            )

        return (
            f"You are updating release notes for **{display_name} {tag}** staging deployment.\n\n"
            f"Here are the accumulated release notes so far:\n\n"
            f"---\n{accumulated_notes}\n---\n\n"
            f"Now incorporate the following PR:\n\n"
            f"### PR #{pr_number}: {pr_title}\n"
            + (f"**URL:** {pr_url}\n" if pr_url else "")
            + f"**Description:** {pr_body[:1000]}\n\n"
            f"**Diff:**\n```\n{diff_text}\n```\n\n"
            + (f"**Key files:**\n{file_contents}\n\n" if file_contents else "")
            + f"Update the release notes to include changes from this PR. "
            f"Merge related items, don't just append. "
            f"Return the COMPLETE updated document."
            + polish_note
        )

    async def _condense_notes(self, notes: str, display_name: str, tag: str) -> str:
        """Summarize notes if they exceed the max length."""
        try:
            response = await self._anthropic.messages.create(
                model=self._config.changelog_model,
                max_tokens=4096,
                messages=[{
                    "role": "user",
                    "content": (
                        f"These release notes for {display_name} {tag} are too long ({len(notes)} chars). "
                        f"Condense them to under {MAX_ACCUMULATED_NOTES_CHARS} chars while preserving "
                        f"all important information, the document structure, and the Testing Guide.\n\n"
                        f"{notes}"
                    ),
                }],
            )
            return response.content[0].text
        except Exception:
            log.exception("Failed to condense notes — truncating instead")
            return notes[:MAX_ACCUMULATED_NOTES_CHARS]

    async def _generate_release_title(self, notes_md: str, display_name: str) -> str:
        """Use Claude to produce a short descriptive title from the release notes."""
        try:
            response = await self._anthropic.messages.create(
                model=self._config.changelog_model,
                max_tokens=100,
                messages=[{
                    "role": "user",
                    "content": (
                        "Below are release notes for a staging deployment. "
                        "Write a concise 5-10 word title that summarizes the main changes. "
                        "Return ONLY the title text, no quotes or extra formatting.\n\n"
                        f"{notes_md[:3000]}"
                    ),
                }],
            )
            title = response.content[0].text.strip().strip('"\'').replace("\n", " ")
            return title[:200]
        except Exception:
            log.exception("Failed to generate release title — using fallback")
            return f"{display_name} release"

    async def _publish_to_confluence(
        self, display_name: str, tag: str, notes_md: str, release_title: str = "",
    ) -> str:
        """Publish notes to Confluence. Returns page URL or error message."""
        parent_id = self._config.confluence_changelog_parent_id
        if not parent_id:
            return "Error: confluence_changelog_parent_id not configured"

        # Discover space_key from parent page
        space_key = await self._get_space_key(parent_id)
        if not space_key:
            return "Error: could not determine Confluence space key from parent page"

        release_title = release_title or f"{display_name} {tag} Staging Release"

        # Check if summary/index page exists
        summary_title = f"{display_name} Changelog"
        summary_page = await self._confluence.find_page_by_title(space_key, summary_title)
        summary_page_id = summary_page["id"] if summary_page else None

        # Create or update the release page
        body_html = _markdown_to_confluence_html(notes_md)
        release_parent = summary_page_id or parent_id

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
                space_key, release_title, body_html, parent_page_id=release_parent,
            )
            if not result:
                return f"Error: failed to create release page '{release_title}'"
            page_id = result["id"]
            log.info("Created release page: %s (id: %s)", release_title, page_id)

        base_url = self._config.confluence_base_url.rstrip("/")
        release_url = f"{base_url}/spaces/{space_key}/pages/{page_id}/{release_title.replace(' ', '+')}"

        # Update or create the index page
        today = date.today().isoformat()
        if summary_page:
            full_page = await self._confluence.get_page_with_body(summary_page["id"])
            existing_html = (
                full_page.get("body", {}).get("storage", {}).get("value", "")
                if full_page else ""
            )
            index_html = _build_index_html(existing_html, today, release_title, release_url, tag)
            version = full_page.get("version", {}).get("number", 1) if full_page else 1
            await self._confluence.update_page(
                summary_page["id"], summary_title, index_html, version + 1,
            )
            log.info("Updated index page: %s", summary_title)
        else:
            index_html = _build_index_html("", today, release_title, release_url, tag)
            new_summary = await self._confluence.create_page(
                space_key, summary_title, index_html, parent_page_id=parent_id,
            )
            if new_summary:
                log.info("Created index page: %s (id: %s)", summary_title, new_summary["id"])

        return release_url

    async def _get_space_key(self, page_id: str) -> str | None:
        """Get the space key for a page."""
        session = await self._confluence._get_session()
        base = self._config.confluence_base_url.rstrip("/")
        url = f"{base}/rest/api/content/{page_id}"
        async with session.get(url, params={"expand": "space"}) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            return data.get("space", {}).get("key")
