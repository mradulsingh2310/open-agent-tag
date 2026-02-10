"""Figma REST API — search files/components + read file structure + comments."""

from __future__ import annotations

import logging

import aiohttp

from strike.utils.config import Settings

log = logging.getLogger("strike.figma")

FIGMA_API = "https://api.figma.com/v1"


class FigmaClient:
    def __init__(self, config: Settings) -> None:
        self._token = config.figma_access_token
        self._team_id = config.figma_team_id
        self._project_ids = config.figma_project_ids
        self._cached_team_project_ids: list[str] | None = None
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

    # ── Team projects ────────────────────────────────────────────────

    async def _get_team_project_ids(self) -> list[str]:
        """Fetch all project IDs for the team. Cached after first call."""
        if self._cached_team_project_ids is not None:
            return self._cached_team_project_ids

        session = await self._get_session()
        url = f"{FIGMA_API}/teams/{self._team_id}/projects"
        async with session.get(url) as resp:
            if resp.status != 200:
                log.warning("Failed to fetch team projects: %d", resp.status)
                return []
            data = await resp.json()

        self._cached_team_project_ids = [
            str(p["id"]) for p in data.get("projects", [])
        ]
        log.info("Discovered %d Figma projects for team %s", len(self._cached_team_project_ids), self._team_id)
        return self._cached_team_project_ids

    # ── Search ────────────────────────────────────────────────────────

    async def search(self, query: str, project_id: str | None = None) -> str:
        """Search Figma files by name across team projects."""
        session = await self._get_session()
        query_lower = query.lower()

        if project_id:
            project_ids = [project_id]
        elif self._project_ids:
            project_ids = self._project_ids
        else:
            project_ids = await self._get_team_project_ids()

        if not project_ids:
            return "No Figma projects found. Check FIGMA_TEAM_ID and FIGMA_ACCESS_TOKEN."

        matches = []
        for pid in project_ids:
            url = f"{FIGMA_API}/projects/{pid}/files"
            async with session.get(url) as resp:
                if resp.status != 200:
                    log.warning("Figma project %s fetch failed: %d", pid, resp.status)
                    continue

                data = await resp.json()

            for f in data.get("files", []):
                name = f.get("name", "")
                if query_lower in name.lower():
                    file_key = f.get("key", "?")
                    last_modified = f.get("last_modified", "?")
                    figma_url = f"https://www.figma.com/file/{file_key}"
                    matches.append(
                        f"• **{name}** (key: {file_key})\n"
                        f"  Last modified: {last_modified}\n"
                        f"  {figma_url}"
                    )

        if not matches:
            return f"No Figma files matching '{query}'"

        return "\n\n".join(matches)

    # ── Read File ─────────────────────────────────────────────────────

    async def read_file(
        self,
        file_key: str,
        node_id: str | None = None,
        include_comments: bool = True,
    ) -> str:
        """Read a Figma file's structure and optionally its comments."""
        session = await self._get_session()
        parts = []

        # Fetch file structure
        url = f"{FIGMA_API}/files/{file_key}"
        params = {}
        if node_id:
            params["ids"] = node_id

        async with session.get(url, params=params) as resp:
            if resp.status != 200:
                body = await resp.text()
                return f"Failed to read Figma file {file_key} ({resp.status}): {body[:200]}"

            data = await resp.json()

        file_name = data.get("name", "Untitled")
        figma_url = f"https://www.figma.com/file/{file_key}"
        parts.append(f"## {file_name}\n{figma_url}\n")

        # Walk the document tree (limited depth)
        document = data.get("document", {})
        tree_lines = _walk_tree(document, max_depth=4)
        parts.append("### Structure\n" + "\n".join(tree_lines))

        # Fetch comments
        if include_comments:
            comments_url = f"{FIGMA_API}/files/{file_key}/comments"
            async with session.get(comments_url) as resp:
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
