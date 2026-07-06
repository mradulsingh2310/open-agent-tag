"""Webhook review session manager and review trigger.

Tracks in-progress PR reviews triggered by webhooks, supports mid-review
commit queuing, and orchestrates the actual review pipeline.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from open_agent_tag.agents.events import Error, Result
from open_agent_tag.agents.runner import run_agent
from open_agent_tag.common.flags import MessageFlags
from open_agent_tag.db.models.enums import (
    ConversationSource,
    PRReviewIterationSource,
    PRReviewIterationStatus,
)
from open_agent_tag.db.repositories.conversation_repo import ConversationRepository
from open_agent_tag.db.repositories.pr_review_repo import PrReviewRepository
from open_agent_tag.db.repositories.user_repo import UserRepository
from open_agent_tag.services.pr_review_service import PrReviewService

log = logging.getLogger("open_agent_tag.review_session")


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


async def _resolve_user_for_webhook(
    session,
    *,
    sender_login: str | None,
    pr_author_login: str | None,
    github_client=None,
    repo_name: str | None = None,
    pr_number: int | None = None,
) -> int | None:
    """Resolve a Open Agent Tag user ID for a webhook-triggered review.

    Resolution order:
    1. Try matching sender/author login by email prefix (fast, no API)
    2. Fetch public email from GitHub profile and match/create
    3. Extract commit author email from the PR's commits and match/create
    """
    user_repo = UserRepository(session)

    # 1. Try matching by email prefix (fast, no API call)
    for login in [sender_login, pr_author_login]:
        if login:
            user = await user_repo.find_by_github_login(login)
            if user:
                return user.id

    if not github_client:
        return None

    # 2. Fetch public email from GitHub profile
    for login in [sender_login, pr_author_login]:
        if not login:
            continue
        try:
            gh_user = await github_client.get_user(login)
            email = gh_user.get("email") if gh_user else None
            if email:
                user, created = await user_repo.create_or_get_by_email(
                    email=email,
                    display_name=gh_user.get("name") or login,
                )
                if created:
                    log.info("Created Open Agent Tag user for GitHub login=%s email=%s", login, email)
                return user.id
        except Exception:
            log.debug("Failed to fetch GitHub user %s", login, exc_info=True)

    # 3. Extract email from PR commit history (works even with private emails)
    if repo_name and pr_number:
        try:
            commits = await github_client.get_pr_commits(repo_name, pr_number)
            for commit in commits:
                commit_author = commit.get("commit", {}).get("author", {})
                email = commit_author.get("email")
                if not email or "noreply" in email:
                    continue
                name = commit_author.get("name") or pr_author_login or sender_login or ""
                user, created = await user_repo.create_or_get_by_email(
                    email=email,
                    display_name=name,
                )
                if created:
                    log.info("Created Open Agent Tag user from commit email=%s", email)
                return user.id
        except Exception:
            log.debug("Failed to extract email from PR commits", exc_info=True)

    return None


async def trigger_webhook_review(
    deps: dict,
    repo_name: str,
    pr_number: int,
    head_sha: str,
    *,
    sender_login: str | None = None,
) -> None:
    """Run a full PR review and post results to GitHub.

    Uses the main run_agent() pipeline — same agent, tools, and hooks as the
    web/Slack transports.

    Args:
        deps: Shared dependency dict (github_client, review_session_manager,
              services, session_factory, etc.)
        sender_login: GitHub login of the user who triggered the webhook event
                      (e.g., who added the label or pushed commits). Used to
                      resolve a Open Agent Tag user for conversation ownership. Falls
                      back to the PR author if the sender can't be matched.
    """
    review_session_manager: WebhookReviewSessionManager = deps["review_session_manager"]
    services = deps["services"]
    session_key = f"{repo_name}:{pr_number}"

    log.info("Starting webhook review: %s (SHA %s, sender=%s)", session_key, head_sha[:8], sender_login)

    # ── Persist review iteration in DB ─────────────────────────────────
    iteration_id = None
    conv_id = None
    try:
        session_factory = deps.get("session_factory")
        github_client = deps.get("github_client")
        if session_factory and github_client:
            async with session_factory() as session:
                # Resolve the Open Agent Tag user: sender first, then PR author
                pr_data = await github_client.get_pr_raw(repo_name, pr_number)
                pr_author_login = pr_data.get("user", {}).get("login") if pr_data else None

                user_id = await _resolve_user_for_webhook(
                    session,
                    sender_login=sender_login,
                    pr_author_login=pr_author_login,
                    github_client=github_client,
                    repo_name=repo_name,
                    pr_number=pr_number,
                )

                conv_id = None
                if user_id:
                    conv = await ConversationRepository(session).create(
                        owner_id=user_id,
                        source=ConversationSource.REVIEW,
                        title=f"Webhook review: {repo_name} #{pr_number}",
                    )
                    conv_id = conv.id

                if conv_id:
                    service = PrReviewService(session, github_client)
                    result = await service.register_review(
                        repo_name=repo_name,
                        pr_number=pr_number,
                        conversation_id=conv_id,
                        source=PRReviewIterationSource.WEBHOOK,
                        user_id=user_id,
                    )
                    iteration_id = int(result["iteration_id"])
                else:
                    log.warning(
                        "No Open Agent Tag user found for sender=%s or PR author=%s — "
                        "iteration will not have a linked conversation",
                        sender_login, pr_author_login,
                    )

                await session.commit()

            log.info(
                "Persisted webhook review iteration %s for %s (user_id=%s)",
                iteration_id, session_key, user_id,
            )
    except Exception:
        log.exception("Failed to persist webhook review iteration for %s", session_key)

    # Build the review prompt
    prompt = (
        f"Review PR #{pr_number} in repo '{repo_name}'. "
        f"The head SHA is {head_sha}. "
        f"Follow the standard PR review workflow: gather data, triage if needed, "
        f"spawn review agents, verify findings, and post the review to GitHub."
    )

    flags = MessageFlags(raw_query=prompt)
    session_factory = deps.get("session_factory")
    conversation_id = conv_id if conv_id else None

    try:
        # Register the session so mid-review commits can be queued
        task = asyncio.current_task()
        await review_session_manager.start_session(
            session_key, repo_name, pr_number, head_sha, task,
        )

        # Use the main agent runner — same pipeline as web/Slack
        async for event in run_agent(
            user_query=prompt,
            flags=flags,
            config=services.config,
            sdk_manager=services.sdk_manager,
            mcp_server=services.mcp_server,
            worktree_root=(
                str(services.worktree_manager.WORKTREE_ROOT)
                if services.worktree_manager
                else None
            ),
            worktree_manager=services.worktree_manager,
            repo_manager=services.repo_manager,
            can_code=False,
            session_store=services.session_store,
            session_id=f"webhook_{session_key}",
            conversation_id=conversation_id,
        ):
            if isinstance(event, Result):
                log.info("Review completed for %s (cost=$%.4f)", session_key, event.total_cost_usd)

                # Extract token counts from usage
                usage = event.usage or {}
                input_tokens = usage.get("input_tokens", 0)
                output_tokens = usage.get("output_tokens", 0)

                if iteration_id and session_factory:
                    try:
                        async with session_factory() as s:
                            await PrReviewRepository(s).update_iteration_status(
                                iteration_id,
                                PRReviewIterationStatus.COMPLETED,
                                cost_usd=event.total_cost_usd,
                                input_tokens=input_tokens,
                                output_tokens=output_tokens,
                            )
                            await s.commit()
                    except Exception:
                        log.exception("Failed to update iteration status for %s", session_key)

                # Post cost summary as a collapsible comment on the PR
                await _post_cost_comment(
                    deps,
                    repo_name,
                    pr_number,
                    cost_usd=event.total_cost_usd,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    model=event.last_model,
                    round_count=event.round_count,
                )
            elif isinstance(event, Error):
                log.error("Review error for %s: %s", session_key, event.message)

        # ── Mid-review commit handling ────────────────────────────
        await _finalize_with_sync(deps, session_key, repo_name, pr_number, head_sha)

    except asyncio.CancelledError:
        log.info("Review cancelled for %s", session_key)
    except Exception:
        log.exception("Review failed for %s", session_key)
        if iteration_id and session_factory:
            try:
                async with session_factory() as s:
                    await PrReviewRepository(s).update_iteration_status(
                        iteration_id, PRReviewIterationStatus.FAILED,
                    )
                    await s.commit()
            except Exception:
                log.exception("Failed to update failed iteration status")
    finally:
        review_session_manager.end_session(session_key)


async def _post_cost_comment(
    deps: dict,
    repo_name: str,
    pr_number: int,
    *,
    cost_usd: float,
    input_tokens: int,
    output_tokens: int,
    model: str,
    round_count: int,
) -> None:
    """Post a collapsible cost analytics comment on the PR."""
    github_client = deps.get("github_client")
    if not github_client:
        return

    total_tokens = input_tokens + output_tokens
    body = (
        "<details>\n"
        "<summary>⚡ Open Agent Tag Review Cost</summary>\n\n"
        "| Metric | Value |\n"
        "|--------|-------|\n"
        f"| **Total Cost** | ${cost_usd:.4f} |\n"
        f"| **Input Tokens** | {input_tokens:,} |\n"
        f"| **Output Tokens** | {output_tokens:,} |\n"
        f"| **Total Tokens** | {total_tokens:,} |\n"
        f"| **Model** | `{model}` |\n"
        f"| **Turns** | {round_count} |\n\n"
        "</details>"
    )

    try:
        await github_client.post_issue_comment(repo_name, pr_number, body)
        log.info("Posted cost comment on %s #%s ($%.4f)", repo_name, pr_number, cost_usd)
    except Exception:
        log.exception("Failed to post cost comment on %s #%s", repo_name, pr_number)


async def _finalize_with_sync(
    deps: dict,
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

    review_session_manager: WebhookReviewSessionManager = deps["review_session_manager"]
    github_client = deps.get("github_client")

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
    await trigger_webhook_review(deps, repo_name, pr_number, latest_sha, sender_login=None)
