"""Tool dispatcher for routing tool calls to appropriate services."""

from __future__ import annotations

import fnmatch
import logging
import time
from typing import Any

from open_agent_tag.common.context import current_user_id
from open_agent_tag.common.retry import retry
from open_agent_tag.infra.telemetry import get_instruments


def _filter_diff_files(
    files: list[dict],
    app_paths: list[str],
    all_app_paths: dict[str, list[str]],
) -> list[dict]:
    """Keep files matching this app's paths OR shared files (matching no app).

    Excludes files belonging exclusively to other apps.
    """
    filtered = []
    for f in files:
        fname = f["filename"]
        if any(fnmatch.fnmatch(fname, p) for p in app_paths):
            filtered.append(f)
            continue
        belongs_to_other = any(
            any(fnmatch.fnmatch(fname, p) for p in paths)
            for paths in all_app_paths.values()
            if paths is not app_paths
        )
        if not belongs_to_other:
            filtered.append(f)
    return filtered


log = logging.getLogger("open_agent_tag.tools")


class ToolDispatcher:
    """Routes tool calls to the appropriate service."""

    def __init__(
        self,
        *,
        repo_manager,
        confluence_client,
        figma_client,
        memory,
        github_client=None,
        slack_context_client=None,
        jam_client=None,
        grafana_client=None,
        lucid_export_client=None,
        lucid_mcp=None,
        session_factory=None,
        review_tools=None,
    ):
        self._repo_manager = repo_manager
        self._confluence = confluence_client
        self._figma = figma_client
        self._memory = memory
        self._github = github_client
        self._slack = slack_context_client
        self._jam = jam_client
        self._grafana = grafana_client
        self._lucid_export = lucid_export_client
        self._lucid_mcp = lucid_mcp
        self._session_factory = session_factory
        self._review_tools = review_tools

    @retry(max_retries=3, soft_fail=True)
    async def dispatch(self, tool_name: str, tool_input: dict[str, Any]) -> str | list[dict]:
        instruments = get_instruments()
        attrs = {"tool_name": tool_name}

        if instruments["tool_calls"]:
            instruments["tool_calls"].add(1, attrs)

        start = time.monotonic()
        try:
            handler = getattr(self, f"_handle_{tool_name}", None)
            if not handler:
                return f"Unknown tool: {tool_name}"
            return await handler(tool_input)
        finally:
            if instruments["tool_duration"]:
                elapsed_ms = (time.monotonic() - start) * 1000
                instruments["tool_duration"].record(elapsed_ms, attrs)

    # ── Code tools ────────────────────────────────────────────────────

    async def _handle_search_code(self, inp: dict) -> str:
        return await self._repo_manager.search(
            pattern=inp["pattern"],
            repo=inp.get("repo"),
            file_glob=inp.get("file_glob"),
        )

    async def _handle_read_file(self, inp: dict) -> str:
        return await self._repo_manager.read_file(
            repo=inp["repo"],
            path=inp["path"],
            start_line=inp.get("start_line"),
            end_line=inp.get("end_line"),
        )

    async def _handle_list_files(self, inp: dict) -> str:
        return await self._repo_manager.list_files(
            repo=inp["repo"],
            path=inp.get("path"),
            glob_pattern=inp.get("glob_pattern"),
        )

    # ── Confluence tools ──────────────────────────────────────────────

    async def _handle_search_confluence(self, inp: dict) -> str:
        return await self._confluence.search(
            query=inp["query"],
            space=inp.get("space"),
            limit=inp.get("limit", 10),
        )

    async def _handle_read_confluence_page(self, inp: dict) -> str:
        return await self._confluence.read_page(page_id=inp["page_id"])

    async def _handle_list_confluence_images(self, inp: dict) -> str:
        return await self._confluence.list_confluence_images(page_id=inp["page_id"])

    async def _handle_fetch_confluence_image(self, inp: dict) -> list[dict]:
        return await self._confluence.fetch_confluence_image(
            page_id=inp["page_id"], filename=inp["filename"]
        )

    # ── Figma tools ───────────────────────────────────────────────────

    async def _handle_browse_figma_files(self, inp: dict) -> str:
        return await self._figma.browse_files(
            project_id=inp.get("project_id"),
        )

    async def _handle_read_figma_file(self, inp: dict) -> str:
        return await self._figma.read_file(
            file_key=inp["file_key"],
            node_id=inp.get("node_id"),
            depth=inp.get("depth", 2),
            include_comments=inp.get("include_comments", True),
        )

    # ── Memory tools ──────────────────────────────────────────────────

    def _get_user_id(self) -> int:
        """Get the current user ID from the ContextVar.  Raises if not set."""
        user_id = current_user_id.get()
        if user_id is None:
            raise RuntimeError(
                "current_user_id ContextVar not set — memory tools require an authenticated user"
            )
        return user_id

    async def _handle_memory_search(self, inp: dict) -> str:
        user_id = self._get_user_id()
        results = await self._memory.search(
            query=inp["query"],
            user_id=user_id,
            limit=inp.get("limit", 5),
        )
        if not results:
            return "No memories found."
        import json

        return json.dumps(results, default=str)

    async def _handle_memory_store(self, inp: dict) -> str:
        user_id = self._get_user_id()
        result = await self._memory.store(
            content=inp["content"],
            user_id=user_id,
            category=inp["category"],
            source=inp["source"],
            related_query=inp.get("related_query"),
        )
        import json

        return json.dumps(result, default=str)

    # ── Pull Request tools ────────────────────────────────────────────

    async def _handle_list_pull_requests(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GitHub App is not configured."
        return await self._github.list_open_prs(
            repo=inp["repo"],
            keyword=inp.get("keyword"),
        )

    async def _handle_get_pull_request(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GitHub App is not configured."
        return await self._github.get_pr(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
        )

    async def _handle_get_pr_diff(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GitHub App is not configured."
        return await self._github.get_pr_diff(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
            path_filter=inp.get("path_filter"),
        )

    async def _handle_read_pr_file(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GitHub App is not configured."
        return await self._github.read_pr_file(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
            path=inp["path"],
        )

    async def _handle_get_pr_files_list(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GitHub App is not configured."
        import json

        files = await self._github.get_pr_files_list(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
        )
        if not files:
            return f"No files found in PR #{inp['pr_number']}."
        summary = []
        for f in files:
            summary.append({
                "filename": f["filename"],
                "status": f.get("status", "unknown"),
                "additions": f.get("additions", 0),
                "deletions": f.get("deletions", 0),
            })
        return json.dumps(summary, indent=2)

    async def _handle_post_pr_review(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GitHub App is not configured."
        return await self._github.post_review(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
            body=inp["body"],
            event="COMMENT",
            comments=inp["comments"],
        )

    async def _handle_get_pr_review_comments(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GitHub App is not configured."
        return await self._github.get_review_comments(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
        )

    async def _handle_reply_to_pr_comment(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GitHub App is not configured."
        return await self._github.reply_to_review_comment(
            repo=inp["repo"],
            pr_number=inp["pr_number"],
            comment_id=inp["comment_id"],
            body=inp["body"],
        )

    async def _handle_register_pr_review(self, inp: dict) -> str:
        if not self._github:
            return "PR tools not available — GitHub App is not configured."
        if not self._session_factory:
            return "Database not available for PR review registration."

        from open_agent_tag.common.context import (
            current_conversation_id,
            current_slack_context,
            current_user_id,
        )
        from open_agent_tag.db.models.enums import PRReviewIterationSource

        conv_id = current_conversation_id.get()
        user_id = current_user_id.get()

        if not conv_id:
            return "No active conversation — cannot register PR review."

        slack_ctx = current_slack_context.get()
        source = PRReviewIterationSource.SLACK if slack_ctx else PRReviewIterationSource.CHAT

        async with self._session_factory() as session:
            from open_agent_tag.services.pr_review_service import PrReviewService

            service = PrReviewService(session, self._github)
            result = await service.register_review(
                repo_name=inp["repo"],
                pr_number=inp["pr_number"],
                conversation_id=conv_id,
                source=source,
                user_id=user_id,
            )
            await session.commit()

        return f"PR review registered. Iteration ID: {result['iteration_id']}"

    # ── Slack context tools ──────────────────────────────────────────

    _SLACK_UNAVAILABLE = "Slack context tools not available — SLACK_USER_TOKEN not configured."

    async def _handle_search_slack(self, inp: dict) -> str:
        if not self._slack:
            return self._SLACK_UNAVAILABLE
        return await self._slack.search_messages(
            query=inp["query"],
            count=inp.get("count", 20),
            sort=inp.get("sort", "timestamp"),
        )

    async def _handle_read_slack_thread(self, inp: dict) -> str:
        if not self._slack:
            return self._SLACK_UNAVAILABLE
        return await self._slack.read_thread(
            channel=inp["channel"],
            thread_ts=inp["thread_ts"],
            user_query=inp.get("user_query"),
        )

    async def _handle_resolve_slack_link(self, inp: dict) -> str:
        if not self._slack:
            return self._SLACK_UNAVAILABLE
        return await self._slack.resolve_link(url=inp["url"])

    async def _handle_list_slack_channels(self, inp: dict) -> str:
        if not self._slack:
            return self._SLACK_UNAVAILABLE
        return self._slack.list_channels()

    async def _handle_fetch_slack_image(self, inp: dict) -> list[dict]:
        if not self._slack:
            return [{"type": "text", "text": self._SLACK_UNAVAILABLE}]
        return await self._slack.fetch_image(file_id=inp["file_id"])

    async def _handle_fetch_slack_file(self, inp: dict) -> str:
        if not self._slack:
            return self._SLACK_UNAVAILABLE
        return await self._slack.fetch_file(
            file_id=inp["file_id"],
            save_dir=inp.get("save_dir", "."),
        )

    # ── Changelog tools ──────────────────────────────────────────────

    async def _handle_fetch_changelog_pr_diff(self, inp: dict) -> str:
        """Fetch a PR diff, optionally filtered for monorepo app paths."""
        if not self._github:
            return "PR tools not available — GitHub App is not configured."

        repo = inp["repo"]
        pr_number = inp["pr_number"]
        app_paths: list[str] = inp.get("app_paths") or []
        all_app_paths: dict[str, list[str]] = inp.get("all_app_paths") or {}

        if not app_paths:
            return await self._github.get_pr_diff(
                repo=repo,
                pr_number=pr_number,
            )

        # Fetch raw files and filter to this app + shared
        raw_files = await self._github.get_pr_files_list(repo, pr_number)
        files = _filter_diff_files(raw_files, app_paths, all_app_paths)

        if not files:
            return f"No relevant files for this app in PR #{pr_number}."

        lines: list[str] = []
        for f in files:
            patch = f.get("patch", "(binary or too large)")
            entry = (
                f"--- {f['filename']} ({f['status']}, "
                f"+{f.get('additions', 0)}/−{f.get('deletions', 0)})\n"
                f"{patch}"
            )
            lines.append(entry)

        return "\n\n".join(lines)

    # ── Jam.dev tools ─────────────────────────────────────────────────

    _JAM_UNAVAILABLE = "Jam.dev tools not available — JAM_API_KEY not configured."

    async def _handle_get_jam_details(self, inp: dict) -> str:
        if not self._jam:
            return self._JAM_UNAVAILABLE
        return await self._jam.get_details(jam_id=inp["jam_id"])

    async def _handle_get_jam_console_logs(self, inp: dict) -> str:
        if not self._jam:
            return self._JAM_UNAVAILABLE
        return await self._jam.get_console_logs(
            jam_id=inp["jam_id"],
            level=inp.get("level"),
        )

    async def _handle_get_jam_network_requests(self, inp: dict) -> str:
        if not self._jam:
            return self._JAM_UNAVAILABLE
        return await self._jam.get_network_requests(
            jam_id=inp["jam_id"],
            status=inp.get("status"),
        )

    async def _handle_get_jam_screenshot(self, inp: dict) -> list[dict]:
        if not self._jam:
            return [{"type": "text", "text": self._JAM_UNAVAILABLE}]
        return await self._jam.get_screenshot(jam_id=inp["jam_id"])

    async def _handle_get_jam_user_events(self, inp: dict) -> str:
        if not self._jam:
            return self._JAM_UNAVAILABLE
        return await self._jam.get_user_events(jam_id=inp["jam_id"])

    async def _handle_get_jam_video_transcript(self, inp: dict) -> str:
        if not self._jam:
            return self._JAM_UNAVAILABLE
        return await self._jam.get_video_transcript(jam_id=inp["jam_id"])

    async def _handle_analyze_jam_video(self, inp: dict) -> str:
        if not self._jam:
            return self._JAM_UNAVAILABLE
        return await self._jam.analyze_video(jam_id=inp["jam_id"])

    # ── Grafana tools ─────────────────────────────────────────────────

    _GRAFANA_UNAVAILABLE = "Grafana tools not available — GRAFANA_URL/GRAFANA_TOKEN not configured."

    async def _handle_query_grafana_logs(self, inp: dict) -> str:
        if not self._grafana:
            return self._GRAFANA_UNAVAILABLE
        return await self._grafana.query_loki(
            query=inp["query"],
            start=inp.get("start"),
            end=inp.get("end"),
            limit=inp.get("limit", 100),
        )

    async def _handle_search_grafana_dashboards(self, inp: dict) -> str:
        if not self._grafana:
            return self._GRAFANA_UNAVAILABLE
        return await self._grafana.search_dashboards(query=inp["query"])

    # ── Lucid Charts tools ───────────────────────────────────────────

    _LUCID_EXPORT_UNAVAILABLE = "Lucid export not available — LUCID_API_KEY not configured."
    _LUCID_MCP_UNAVAILABLE = "Lucid MCP not available — run scripts/lucid_mcp_setup.py first."

    async def _handle_export_lucid_diagram(self, inp: dict) -> list[dict]:
        if not self._lucid_export:
            return [{"type": "text", "text": self._LUCID_EXPORT_UNAVAILABLE}]
        return await self._lucid_export.export_document_image(
            document_id=inp["document_id"],
            page_id=inp.get("page_id", "0_0"),
        )

    async def _handle_lucid_mcp_call(self, inp: dict) -> str:
        """Generic handler that forwards calls to any Lucid MCP tool."""
        if not self._lucid_mcp:
            return self._LUCID_MCP_UNAVAILABLE
        tool_name = inp.get("tool_name", "")
        arguments = inp.get("arguments", {})
        return await self._lucid_mcp.call_tool(tool_name, arguments)

    async def _handle_list_lucid_tools(self, inp: dict) -> str:
        """List available Lucid MCP tools."""
        if not self._lucid_mcp:
            return self._LUCID_MCP_UNAVAILABLE
        descs = self._lucid_mcp.get_tool_descriptions()
        if not descs:
            return "No Lucid MCP tools available. Server may not be connected."
        lines = [f"- **{name}**: {desc}" for name, desc in descs.items()]
        return f"Available Lucid MCP tools ({len(lines)}):\n\n" + "\n".join(lines)

    # ── Review tools ─────────────────────────────────────────────────

    _REVIEW_UNAVAILABLE = "Review tools not available."

    async def _handle_create_review_worktree(self, inp: dict) -> str:
        if not self._review_tools:
            return self._REVIEW_UNAVAILABLE
        return await self._review_tools.create_review_worktree(
            repo=inp["repo"], pr_number=inp["pr_number"]
        )

    async def _handle_cleanup_review_worktree(self, inp: dict) -> str:
        if not self._review_tools:
            return self._REVIEW_UNAVAILABLE
        return await self._review_tools.cleanup_review_worktree(
            repo=inp["repo"], pr_number=inp["pr_number"]
        )

    async def _handle_get_diff_tree(self, inp: dict) -> str:
        if not self._review_tools:
            return self._REVIEW_UNAVAILABLE
        return await self._review_tools.get_diff_tree(
            worktree_path=inp["worktree_path"]
        )

    async def _handle_get_diff_tree_detail(self, inp: dict) -> str:
        if not self._review_tools:
            return self._REVIEW_UNAVAILABLE
        return await self._review_tools.get_diff_tree_detail(
            worktree_path=inp["worktree_path"],
            file_path=inp.get("file_path"),
        )

    async def _handle_run_lint(self, inp: dict) -> str:
        if not self._review_tools:
            return self._REVIEW_UNAVAILABLE
        return await self._review_tools.run_lint(
            repo=inp["repo"],
            worktree_path=inp["worktree_path"],
        )

    async def _handle_get_pr_ci_status(self, inp: dict) -> str:
        if not self._review_tools:
            return self._REVIEW_UNAVAILABLE
        return await self._review_tools.get_pr_ci_status(
            repo=inp["repo"], pr_number=inp["pr_number"]
        )
