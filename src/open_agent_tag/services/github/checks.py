"""GitHub checks mixin — CI check runs and job logs."""

from __future__ import annotations

import logging

log = logging.getLogger("open_agent_tag.github.checks")


class GitHubChecksMixin:
    """Mixin providing GitHub Actions check run operations."""

    async def get_pr_check_runs(self, repo: str, pr_number: int) -> str:
        """Get CI check runs for a PR's head commit.

        Returns a formatted summary of all check runs with their status,
        plus the last N lines of any failed job's log.
        """
        owner, slug = self._resolve(repo)

        # 1. Get PR to find head SHA
        status, pr_data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/pulls/{pr_number}"
        )
        if status != 200:
            return f"Failed to fetch PR #{pr_number}: {self._format_error(status, pr_data, headers)}"

        head_sha = pr_data["head"]["sha"]

        # 2. Get check runs for this commit
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/commits/{head_sha}/check-runs",
            per_page="100",
        )
        if status != 200:
            return f"Failed to fetch check runs: {self._format_error(status, data, headers)}"

        check_runs: list[dict] = data.get("check_runs", [])
        if not check_runs:
            return f"No CI check runs found for PR #{pr_number} (SHA: {head_sha[:8]})"

        # 3. Format results
        lines = [f"CI Status for PR #{pr_number} (SHA: {head_sha[:8]})\n"]

        failed_jobs: list[dict] = []
        for cr in check_runs:
            name = cr.get("name", "unknown")
            status_val = cr.get("status", "unknown")
            conclusion = cr.get("conclusion") or status_val
            emoji = _conclusion_emoji(conclusion)

            lines.append(f"  {emoji} {name}: {conclusion}")

            if conclusion == "failure":
                failed_jobs.append(cr)

        # 4. Fetch logs for failed jobs (last 100 lines each)
        if failed_jobs:
            lines.append("\n--- Failed Job Logs ---\n")
            for job in failed_jobs[:3]:  # Limit to 3 failed jobs
                job_name = job.get("name", "unknown")
                # check_runs have an external_id or we can use the details_url
                # The check run ID can be used to get annotations
                cr_id = job.get("id")
                if cr_id:
                    log_tail = await self._get_check_run_annotations(
                        owner, slug, cr_id
                    )
                    if log_tail:
                        lines.append(f"  [{job_name}]:")
                        lines.append(log_tail)
                        lines.append("")

        return "\n".join(lines)

    async def _get_check_run_annotations(
        self, owner: str, slug: str, check_run_id: int
    ) -> str:
        """Fetch annotations (error messages) for a failed check run."""
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/check-runs/{check_run_id}/annotations",
            per_page="50",
        )
        if status != 200:
            return ""

        annotations: list[dict] = data if isinstance(data, list) else []
        if not annotations:
            return "  (no annotations available)"

        lines = []
        for ann in annotations[:20]:  # Limit to 20 annotations
            level = ann.get("annotation_level", "notice")
            path = ann.get("path", "")
            start = ann.get("start_line", "")
            msg = ann.get("message", "")
            title = ann.get("title", "")

            prefix = f"    {level}: {path}:{start}"
            if title:
                prefix += f" — {title}"
            lines.append(prefix)
            if msg:
                # Indent and truncate long messages
                msg_lines = msg.strip().split("\n")[:5]
                for ml in msg_lines:
                    lines.append(f"      {ml}")

        if len(annotations) > 20:
            lines.append(f"    ... and {len(annotations) - 20} more annotations")

        return "\n".join(lines)


def _conclusion_emoji(conclusion: str) -> str:
    return {
        "success": "✅",
        "failure": "❌",
        "cancelled": "⏹️",
        "skipped": "⏭️",
        "neutral": "➖",
        "timed_out": "⏰",
        "action_required": "⚠️",
        "in_progress": "🔄",
        "queued": "🕐",
    }.get(conclusion, "❓")
