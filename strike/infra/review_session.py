"""Webhook review session manager and review trigger.

Tracks in-progress PR reviews triggered by webhooks, supports mid-review
commit queuing, and orchestrates the actual review pipeline.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from aiohttp import web

log = logging.getLogger("strike.review_session")


@dataclass
class ReviewSession:
    """State for a single webhook-triggered PR review."""

    session_key: str  # "{repo_name}:{pr_number}"
    repo_name: str
    pr_number: int
    head_sha: str
    task: asyncio.Task | None = None
    queued_sync_shas: list[str] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)


class WebhookReviewSessionManager:
    """Thread-safe manager for webhook-triggered PR review sessions.

    Tracks which PRs are currently being reviewed and supports queuing
    new commits that arrive mid-review.
    """

    def __init__(self) -> None:
        self._sessions: dict[str, ReviewSession] = {}
        self._lock = asyncio.Lock()

    def is_active(self, key: str) -> bool:
        session = self._sessions.get(key)
        return session is not None and session.task is not None and not session.task.done()

    async def start_session(
        self,
        key: str,
        repo_name: str,
        pr_number: int,
        head_sha: str,
        task: asyncio.Task,
    ) -> ReviewSession:
        async with self._lock:
            # Cancel existing session if any
            existing = self._sessions.get(key)
            if existing and existing.task and not existing.task.done():
                existing.task.cancel()

            session = ReviewSession(
                session_key=key,
                repo_name=repo_name,
                pr_number=pr_number,
                head_sha=head_sha,
                task=task,
            )
            self._sessions[key] = session
            return session

    def enqueue_sync_event(self, key: str, sha: str) -> None:
        session = self._sessions.get(key)
        if session:
            session.queued_sync_shas.append(sha)
            log.info("Enqueued sync SHA %s for session %s", sha[:8], key)

    def drain_sync_events(self, key: str) -> list[str]:
        session = self._sessions.get(key)
        if not session:
            return []
        shas = session.queued_sync_shas[:]
        session.queued_sync_shas.clear()
        return shas

    def end_session(self, key: str) -> None:
        session = self._sessions.pop(key, None)
        if session and session.task and not session.task.done():
            session.task.cancel()
            log.info("Cancelled active review session %s", key)

    def get_session(self, key: str) -> ReviewSession | None:
        return self._sessions.get(key)


# ── Review trigger ────────────────────────────────────────────────────


async def trigger_webhook_review(
    app: web.Application,
    repo_name: str,
    pr_number: int,
    head_sha: str,
) -> None:
    """Run a full PR review and post results to GitHub.

    This creates a Claude Agent SDK session, runs the PR review orchestrator,
    and handles mid-review commit synchronization.
    """
    from claude_agent_sdk import ClaudeSDKClient, ClaudeAgentOptions

    review_session_manager: WebhookReviewSessionManager = app["review_session_manager"]
    session_key = f"{repo_name}:{pr_number}"
    mcp_server = app.get("mcp_server")

    log.info("Starting webhook review: %s (SHA %s)", session_key, head_sha[:8])

    # Build the review prompt
    prompt = (
        f"Review PR #{pr_number} in repo '{repo_name}'. "
        f"The head SHA is {head_sha}. "
        f"Follow the standard PR review workflow: gather data, triage if needed, "
        f"spawn review agents, verify findings, and post the review to GitHub."
    )

    # Create an SDK client for this review
    options = ClaudeAgentOptions(
        model="sonnet",
        prompt=prompt,
        allowed_tools=[
            "mcp__strike__call_tool",
            "mcp__strike__list_tools",
            "mcp__strike__process_large_result",
            "Read",
            "Glob",
            "Grep",
            "Bash",
            "Task",
        ],
        mcp_servers={"strike": mcp_server} if mcp_server else {},
    )

    try:
        async with ClaudeSDKClient(options) as client:
            # Register the session
            task = asyncio.current_task()
            await review_session_manager.start_session(
                session_key, repo_name, pr_number, head_sha, task,
            )

            # Stream agent messages (drives the agentic loop)
            async for message in client.receive_messages():
                # We don't need to process messages for webhook reviews —
                # the orchestrator posts the review via tools.
                pass

        log.info("Review completed for %s", session_key)

        # ── Mid-review commit handling ────────────────────────────
        await _finalize_with_sync(app, session_key, repo_name, pr_number, head_sha)

    except asyncio.CancelledError:
        log.info("Review cancelled for %s", session_key)
    except Exception:
        log.exception("Review failed for %s", session_key)
    finally:
        review_session_manager.end_session(session_key)


async def _finalize_with_sync(
    app: web.Application,
    session_key: str,
    repo_name: str,
    pr_number: int,
    original_head_sha: str,
    iteration: int = 0,
) -> None:
    """After review completes, handle any commits that arrived mid-review.

    If new commits were pushed while reviewing:
    1. Compare original_head_sha with latest queued SHA
    2. Get changed files between them
    3. Re-run review only on changed files
    4. Cap at 3 iterations to prevent infinite loops
    """
    MAX_ITERATIONS = 3

    review_session_manager: WebhookReviewSessionManager = app["review_session_manager"]
    github_client = app.get("github_client")

    queued_shas = review_session_manager.drain_sync_events(session_key)
    if not queued_shas or not github_client:
        return

    if iteration >= MAX_ITERATIONS:
        log.warning(
            "Max sync iterations (%d) reached for %s — posting current findings",
            MAX_ITERATIONS, session_key,
        )
        return

    latest_sha = queued_shas[-1]
    log.info(
        "Mid-review commits detected for %s: %d new SHAs (latest: %s), iteration %d",
        session_key, len(queued_shas), latest_sha[:8], iteration + 1,
    )

    # Get files changed between original review SHA and latest
    changed_files = await github_client.compare_commits(repo_name, original_head_sha, latest_sha)
    if not changed_files:
        log.info("No file changes between %s and %s — skipping re-review", original_head_sha[:8], latest_sha[:8])
        return

    changed_paths = {f["filename"] for f in changed_files}
    log.info(
        "Re-reviewing %d changed files for %s (SHA %s → %s)",
        len(changed_paths), session_key, original_head_sha[:8], latest_sha[:8],
    )

    # TODO: Re-run review agents only on changed files and merge findings
    # For now, trigger a full re-review on the latest SHA
    await trigger_webhook_review(app, repo_name, pr_number, latest_sha)
