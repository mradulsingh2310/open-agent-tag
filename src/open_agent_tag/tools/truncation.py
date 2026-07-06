"""Layered truncation with disk persistence.

Implements the pattern:
    Raw Output → Per-tool limit check
        → Under limit: return as-is
        → Over limit: persist full output to disk → return preview + result_id
            → Agent calls process_large_result(result_id, query) → RLM reads from disk
"""

from __future__ import annotations

import logging
import tempfile
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger("open_agent_tag.tools.truncation")

# ── Per-tool character limits (3 tiers) ──────────────────────────────

TOOL_LIMITS: dict[str, int] = {
    # Tier 1 — Small (20K): listings, metadata, search excerpts
    "search_confluence": 20_000,
    "list_confluence_images": 10_000,
    "browse_figma_files": 20_000,
    "memory_search": 10_000,
    "memory_store": 5_000,
    "list_files": 20_000,
    "list_pull_requests": 20_000,
    "get_pull_request": 20_000,
    "resolve_slack_link": 20_000,
    "list_slack_channels": 10_000,
    "search_grafana_dashboards": 20_000,
    # Tier 2 — Medium (30K): search results, transcripts
    "search_code": 30_000,
    "search_slack": 30_000,
    "get_jam_details": 30_000,
    "get_jam_console_logs": 30_000,
    "get_jam_network_requests": 30_000,
    "get_jam_user_events": 30_000,
    "get_jam_video_transcript": 30_000,
    # Tier 3 — Large (50K): full content reads, diffs, logs
    "read_file": 50_000,
    "read_confluence_page": 50_000,
    "read_figma_file": 50_000,
    "get_pr_diff": 50_000,
    "read_pr_file": 50_000,
    "read_slack_thread": 50_000,
    "fetch_changelog_pr_diff": 50_000,
    "query_grafana_logs": 50_000,
}

GLOBAL_MAX_CHARS = 100_000  # absolute ceiling
PREVIEW_CHARS = 2_000  # inline preview size
DEFAULT_LIMIT = 30_000  # fallback for unknown tools

# ── Disk persistence directory ───────────────────────────────────────

_RESULTS_DIR = Path(tempfile.gettempdir()) / "open-agent-tag-tool-results"


def _ensure_results_dir() -> Path:
    _RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    return _RESULTS_DIR


# ── Public API ───────────────────────────────────────────────────────


def process_tool_result(tool_name: str, text: str) -> dict[str, Any]:
    """Apply per-tool limit; persist to disk if over limit; return MCP result dict."""
    limit = TOOL_LIMITS.get(tool_name, DEFAULT_LIMIT)
    # Clamp to global max
    limit = min(limit, GLOBAL_MAX_CHARS)

    if len(text) <= limit:
        return {"content": [{"type": "text", "text": text}]}

    result_id, preview = persist_result(tool_name, text)
    truncation_notice = (
        f"\n\n[OUTPUT PERSISTED TO DISK — {len(text):,} chars total, "
        f"showing first {PREVIEW_CHARS:,}]\n"
        f"result_id: {result_id}\n"
        f'Use process_large_result(result_id="{result_id}", query="your question") '
        f"to extract focused answers from the full output."
    )
    return {"content": [{"type": "text", "text": preview + truncation_notice}]}


def persist_result(tool_name: str, text: str) -> tuple[str, str]:
    """Write full output to disk. Returns (result_id, preview)."""
    results_dir = _ensure_results_dir()
    result_id = f"{tool_name}-{uuid.uuid4().hex[:12]}"
    path = results_dir / f"{result_id}.txt"
    path.write_text(text, encoding="utf-8")
    log.info(
        "Persisted %s result to disk: %s (%s chars)",
        tool_name,
        result_id,
        f"{len(text):,}",
    )
    preview = text[:PREVIEW_CHARS]
    return result_id, preview


def load_result(result_id: str) -> str | None:
    """Read a persisted result from disk and delete it. Returns None if not found."""
    # Sanitize to prevent path traversal
    safe_id = Path(result_id).name
    path = _ensure_results_dir() / f"{safe_id}.txt"
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    path.unlink(missing_ok=True)
    log.debug("Loaded and deleted persisted result: %s", result_id)
    return text
