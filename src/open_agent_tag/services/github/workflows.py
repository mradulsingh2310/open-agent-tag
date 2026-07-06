"""GitHub workflows mixin — GitHub Actions workflow operations."""

from __future__ import annotations

import logging

import yaml

log = logging.getLogger("open_agent_tag.github.workflows")


class GitHubWorkflowsMixin:
    """Mixin providing GitHub Actions workflow operations."""

    async def get_workflow_run_inputs(self, repo: str, run_id: int) -> dict:
        """Fetch the workflow_dispatch inputs for a specific workflow run."""
        owner, slug = self._resolve(repo)
        status, data, headers = await self._api_get(
            f"/repos/{owner}/{slug}/actions/runs/{run_id}",
        )
        if status != 200:
            log.error(
                "Failed to get workflow run %d: %s",
                run_id,
                self._format_error(status, data, headers),
            )
            return {}
        # GitHub stores workflow_dispatch inputs under event payload
        event = data.get("event", "")
        if event == "workflow_dispatch":
            return data.get("inputs") or {}
        # For non-dispatch events, try head_branch as fallback context
        return {}

    async def get_workflow_file_paths(self, repo: str, workflow_file: str) -> list[str]:
        """Fetch a workflow YAML from the repo and extract on.pull_request.paths."""
        content = await self.get_file_content_at_ref(
            repo,
            f".github/workflows/{workflow_file}",
            "HEAD",
        )
        if not content:
            return []
        try:
            wf = yaml.safe_load(content)
            pr_trigger = wf.get(True, {})  # yaml parses `on` as True
            if not isinstance(pr_trigger, dict):
                return []
            paths = pr_trigger.get("pull_request", {}).get("paths", [])
            return paths if isinstance(paths, list) else []
        except Exception:
            log.warning("Failed to parse workflow YAML %s", workflow_file)
            return []
