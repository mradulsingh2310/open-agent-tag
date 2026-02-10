"""Figma REST API — search files/components + read file structure + comments."""

from __future__ import annotations

import asyncio
import logging

import aiohttp

from strike.utils.config import Settings

log = logging.getLogger("strike.figma")

FIGMA_API = "https://api.figma.com/v1"
MAX_RETRIES = 3


class FigmaClient:
    def __init__(self, config: Settings) -> None:
        self._token = config.figma_access_token
        self._team_id = config.figma_team_id
        self._cached_projects: list[dict[str, str]] | None = None
        self._cached_files: dict[str, list[dict]] | None = None
        self._projects_lock = asyncio.Lock()
        self._files_lock = asyncio.Lock()
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={"X-Figma-Token": self._token}
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _get_with_retry(self, url: str, **kwargs) -> aiohttp.ClientResponse:
        """GET with retry on 429 using Figma's Retry-After header."""
        session = await self._get_session()
        for attempt in range(MAX_RETRIES):
            resp = await session.get(url, **kwargs)
            if resp.status != 429:
                return resp
            retry_after = int(resp.headers.get("Retry-After", 5))
            resp.release()
            log.info("Rate limited on %s, retrying in %ds", url, retry_after)
            await asyncio.sleep(retry_after)
        return resp

    # ── Team projects ────────────────────────────────────────────────

    async def _get_team_projects(self) -> list[dict[str, str]]:
        """Fetch all projects (id + name) for the team. Cached after first call."""
        async with self._projects_lock:
            if self._cached_projects is not None:
                return self._cached_projects

            resp = await self._get_with_retry(
                f"{FIGMA_API}/teams/{self._team_id}/projects"
            )
            async with resp:
                if resp.status != 200:
                    log.warning("Failed to fetch team projects: %d", resp.status)
                    return []
                data = await resp.json()

            self._cached_projects = [
                {"id": str(p["id"]), "name": p.get("name", "")}
                for p in data.get("projects", [])
            ]
            log.info(
                "Discovered %d Figma projects for team %s",
                len(self._cached_projects),
                self._team_id,
            )
            return self._cached_projects

    async def _fetch_project_files(self, pid: str) -> tuple[str, list[dict]]:
        """Fetch files for a single project. Returns (project_id, files)."""
        resp = await self._get_with_retry(f"{FIGMA_API}/projects/{pid}/files")
        async with resp:
            if resp.status != 200:
                log.warning("Figma project %s fetch failed: %d", pid, resp.status)
                return pid, []
            data = await resp.json()
        return pid, data.get("files", [])

    async def _get_all_files(self) -> dict[str, list[dict]]:
        """Fetch file listings for all projects in parallel. Cached after first call."""
        async with self._files_lock:
            if self._cached_files is not None:
                return self._cached_files

            projects = await self._get_team_projects()

            results = await asyncio.gather(
                *(self._fetch_project_files(p["id"]) for p in projects)
            )
            self._cached_files = {pid: files for pid, files in results}

            total = sum(len(files) for files in self._cached_files.values())
            log.info("Cached %d Figma files across %d projects", total, len(self._cached_files))
            return self._cached_files

    # ── Browse ────────────────────────────────────────────────────────

    async def browse_files(self, project_id: str | None = None) -> str:
        """Return a compact list of all Figma files for the agent to evaluate.

        No keyword filtering — the agent decides relevance semantically.
        """
        all_files = await self._get_all_files()
        projects = await self._get_team_projects()
        project_names = {p["id"]: p["name"] for p in projects}

        if project_id:
            scope = {project_id: all_files.get(project_id, [])}
        else:
            scope = all_files

        lines = []
        for pid, files in scope.items():
            proj_name = project_names.get(pid, pid)
            for f in files:
                name = f.get("name", "")
                file_key = f.get("key", "?")
                last_mod = f.get("last_modified", "?")[:10]  # date only
                lines.append(f"- {name} | key: {file_key} | project: {proj_name} | modified: {last_mod}")

        if not lines:
            return "No Figma files found."

        return f"{len(lines)} files:\n" + "\n".join(lines)

    # ── Read File ─────────────────────────────────────────────────────

    async def read_file(
        self,
        file_key: str,
        node_id: str | None = None,
        depth: int = 2,
        include_comments: bool = True,
    ) -> str:
        """Read a Figma file's structure and optionally its comments.

        When node_id is provided, uses the /nodes endpoint for efficiency.
        """
        parts = []

        if node_id:
            # Use /nodes endpoint — fetches only the requested subtree
            resp = await self._get_with_retry(
                f"{FIGMA_API}/files/{file_key}/nodes",
                params={"ids": node_id, "depth": depth},
            )
            async with resp:
                if resp.status != 200:
                    body = await resp.text()
                    return f"Failed to read node {node_id} in {file_key} ({resp.status}): {body[:200]}"
                data = await resp.json()

            file_name = data.get("name", "Untitled")
            figma_url = f"https://www.figma.com/file/{file_key}?node-id={node_id}"
            parts.append(f"## {file_name}\n{figma_url}\n")

            nodes = data.get("nodes", {})
            for nid, node_data in nodes.items():
                doc = node_data.get("document", {})
                tree_lines = _walk_tree(doc, max_depth=depth)
                parts.append(f"### Node {nid}\n" + "\n".join(tree_lines))
        else:
            # Full file fetch with depth limit
            resp = await self._get_with_retry(
                f"{FIGMA_API}/files/{file_key}", params={"depth": depth}
            )
            async with resp:
                if resp.status != 200:
                    body = await resp.text()
                    return f"Failed to read Figma file {file_key} ({resp.status}): {body[:200]}"
                data = await resp.json()

            file_name = data.get("name", "Untitled")
            figma_url = f"https://www.figma.com/file/{file_key}"
            parts.append(f"## {file_name}\n{figma_url}\n")

            document = data.get("document", {})
            tree_lines = _walk_tree(document, max_depth=depth)
            parts.append("### Structure\n" + "\n".join(tree_lines))

        if include_comments:
            resp = await self._get_with_retry(
                f"{FIGMA_API}/files/{file_key}/comments"
            )
            async with resp:
                if resp.status == 200:
                    comments_data = await resp.json()
                    comments = comments_data.get("comments", [])
                    if comments:
                        comment_lines = []
                        for c in comments[:20]:
                            user = c.get("user", {}).get("handle", "?")
                            message = c.get("message", "").strip()
                            if message:
                                comment_lines.append(f"• **{user}**: {message}")
                        if comment_lines:
                            parts.append(
                                "### Comments\n" + "\n".join(comment_lines)
                            )

        return "\n\n".join(parts)


def _walk_tree(node: dict, depth: int = 0, max_depth: int = 4) -> list[str]:
    """Walk Figma document tree and produce an indented outline."""
    if depth > max_depth:
        return []

    lines = []
    name = node.get("name", "")
    node_type = node.get("type", "")
    indent = "  " * depth

    if name and node_type:
        lines.append(f"{indent}- {node_type}: {name}")

    for child in node.get("children", []):
        lines.extend(_walk_tree(child, depth + 1, max_depth))

    return lines
