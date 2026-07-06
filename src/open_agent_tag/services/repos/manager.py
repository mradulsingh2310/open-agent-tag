"""Git clone/pull + grep/glob/read operations on local repo clones."""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from open_agent_tag.common.config import RepoConfig

log = logging.getLogger("open_agent_tag.repo_manager")

MAX_SEARCH_RESULTS = 50
MAX_FILE_LINES = 500

TokenProvider = Callable[[], Awaitable[str]]


class RepoManager:
    def __init__(
        self,
        repos: list[RepoConfig],
        repos_dir: Path,
        token_provider: TokenProvider,
    ) -> None:
        self._repos = {r.name: r for r in repos}
        self._repos_dir = repos_dir
        self._token_provider = token_provider
        self._last_pull: dict[str, float] = {}  # repo_name -> timestamp

    async def _get_token(self) -> str:
        return await self._token_provider()

    def _repo_path(self, name: str) -> Path:
        return self._repos_dir / name

    def github_url(
        self,
        repo_name: str,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> str:
        """Build a GitHub permalink for a file in a repo."""
        repo = self._repos.get(repo_name)
        if not repo:
            return ""
        # https://github.com/org/repo.git → https://github.com/org/repo
        base = repo.url.removesuffix(".git")
        url = f"{base}/blob/{repo.branch}/{path}"
        if start_line and end_line and start_line != end_line:
            url += f"#L{start_line}-L{end_line}"
        elif start_line:
            url += f"#L{start_line}"
        return url

    # ── Sync ──────────────────────────────────────────────────────────

    async def _clone_url(self, url: str) -> str:
        """Inject token into HTTPS URL for authentication."""
        token = await self._get_token()
        if token and url.startswith("https://github.com/"):
            return url.replace(
                "https://github.com/",
                f"https://x-access-token:{token}@github.com/",
            )
        return url

    async def sync_repo(self, repo_name: str) -> None:
        """Clone or pull a single repo by name."""
        repo = self._repos.get(repo_name)
        if repo is None:
            raise KeyError(f"Unknown repo: {repo_name!r}")
        await self._sync_one(repo)

    async def sync_all(self) -> None:
        """Clone or pull all configured repos."""
        tasks = [self._sync_one(r) for r in self._repos.values()]
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _sync_one(self, repo: RepoConfig) -> None:
        path = self._repo_path(repo.name)
        if path.exists():
            log.info("Syncing %s...", repo.name)
            auth_url = await self._clone_url(repo.url)
            await self._run_git(["git", "-C", str(path), "remote", "set-url", "origin", auth_url])
            await self._run_git(
                ["git", "-C", str(path), "fetch", "origin", repo.branch]
            )
            await self._run_git(
                ["git", "-C", str(path), "reset", "--hard", f"origin/{repo.branch}"]
            )
        else:
            log.info("Cloning %s...", repo.name)
            clone_url = await self._clone_url(repo.url)
            await self._run_git(
                ["git", "clone", "--depth=1", "-b", repo.branch, clone_url, str(path)]
            )
        self._last_pull[repo.name] = time.time()

    async def _ensure_fresh(self, repo_name: str, stale_seconds: int = 300) -> None:
        """Pull if the repo hasn't been pulled recently."""
        last = self._last_pull.get(repo_name, 0)
        if time.time() - last > stale_seconds:
            repo = self._repos.get(repo_name)
            if repo:
                await self._sync_one(repo)

    # ── Search ────────────────────────────────────────────────────────

    async def search(
        self,
        pattern: str,
        repo: str | None = None,
        file_glob: str | None = None,
    ) -> str:
        """Grep across repos. Returns formatted matches (truncated)."""
        targets = [repo] if repo and repo in self._repos else list(self._repos.keys())
        all_results: list[str] = []

        for name in targets:
            await self._ensure_fresh(name)
            path = self._repo_path(name)
            if not path.exists():
                continue

            cmd = ["grep", "-rn", "--include=*", "-E", pattern, str(path)]
            if file_glob:
                cmd = [
                    "grep",
                    "-rn",
                    f"--include={file_glob}",
                    "-E",
                    pattern,
                    str(path),
                ]

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await proc.communicate()

            if stdout:
                lines = stdout.decode(errors="replace").splitlines()
                for line in lines[:MAX_SEARCH_RESULTS]:
                    relative = line.replace(str(self._repos_dir) + "/", "")
                    # Attach GitHub link: relative is "RepoName/path/to/file:linenum:content"
                    gh_link = self._annotate_search_line(name, relative)
                    all_results.append(gh_link)

        if not all_results:
            return f"No matches found for pattern: {pattern}"

        truncated = ""
        if len(all_results) == MAX_SEARCH_RESULTS:
            truncated = f"\n\n(showing first {MAX_SEARCH_RESULTS} results)"

        return "\n".join(all_results) + truncated

    def _annotate_search_line(self, repo_name: str, relative_line: str) -> str:
        """Append a GitHub link to a grep result line.

        Input format:  RepoName/path/to/file.java:42:  some code
        Output format: RepoName/path/to/file.java:42:  some code  (https://github.com/…#L42)
        """
        # Split on first ":" after the repo name prefix
        after_repo = relative_line[len(repo_name) + 1 :]  # strip "RepoName/"
        parts = after_repo.split(":", 2)  # ["path/to/file", "42", "  code"]
        if len(parts) >= 2 and parts[1].isdigit():
            file_path = parts[0]
            line_num = int(parts[1])
            url = self.github_url(repo_name, file_path, start_line=line_num)
            return f"{relative_line}  ({url})"
        return relative_line

    # ── Read File ─────────────────────────────────────────────────────

    async def read_file(
        self,
        repo: str,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> str:
        """Read a file with optional line range. Returns numbered lines."""
        if repo not in self._repos:
            return f"Unknown repo: {repo}"

        file_path = self._repo_path(repo) / path
        if not file_path.is_file():
            return f"File not found: {repo}/{path}"

        try:
            content = file_path.read_text(errors="replace")
        except Exception as e:
            return f"Error reading {repo}/{path}: {e}"

        lines = content.splitlines()

        # Apply line range
        start = (start_line or 1) - 1  # Convert to 0-based
        end = end_line or len(lines)
        selected = lines[start:end]

        if len(selected) > MAX_FILE_LINES:
            selected = selected[:MAX_FILE_LINES]
            selected.append(f"\n... (truncated at {MAX_FILE_LINES} lines)")

        # Format with line numbers
        numbered = []
        for i, line in enumerate(selected, start=start + 1):
            numbered.append(f"{i:4d} | {line}")

        url = self.github_url(repo, path, start_line=start + 1, end_line=end)
        return f"## {repo}/{path}  ({url})\n" + "\n".join(numbered)

    # ── List Files ────────────────────────────────────────────────────

    async def list_files(
        self,
        repo: str,
        path: str | None = None,
        glob_pattern: str | None = None,
    ) -> str:
        """List files in a repo directory."""
        if repo not in self._repos:
            return f"Unknown repo: {repo}"

        base = self._repo_path(repo)
        target = base / path if path else base

        if not target.is_dir():
            return f"Directory not found: {repo}/{path or ''}"

        if glob_pattern:
            files = sorted(target.rglob(glob_pattern))
        else:
            files = sorted(target.iterdir())

        result = []
        for f in files[:200]:
            rel = f.relative_to(base)
            # Skip .git internals
            if ".git" in rel.parts:
                continue
            prefix = "📁 " if f.is_dir() else "   "
            result.append(f"{prefix}{rel}")

        if not result:
            return f"No files found in {repo}/{path or ''}"

        return "\n".join(result)

    # ── CLAUDE.md ─────────────────────────────────────────────────────

    def read_claude_md(self, repo: str) -> str | None:
        """Read CLAUDE.md from repo root, or return None if not found."""
        if repo not in self._repos:
            return None
        claude_md_path = self._repo_path(repo) / "CLAUDE.md"
        if claude_md_path.is_file():
            return claude_md_path.read_text(errors="replace")
        return None

    # ── Helpers ───────────────────────────────────────────────────────

    def _safe_cmd_str(self, cmd: list[str]) -> str:
        """Redact tokens from command strings before logging."""
        import re
        joined = " ".join(cmd)
        joined = re.sub(r"x-access-token:[^@]+@", "x-access-token:***@", joined)
        return joined

    async def _run_git(self, cmd: list[str], timeout: int = 60) -> str:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return "Git operation timed out"

        if proc.returncode != 0:
            err = stderr.decode(errors="replace").strip()
            log.warning("Git command failed: %s — %s", self._safe_cmd_str(cmd), err)
            return f"Git error: {err}"

        return stdout.decode(errors="replace")
