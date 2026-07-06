"""Per-event webhook handler functions.

Each handler receives the parsed JSON payload and a deps dict
(which holds shared dependencies like github_client, repo_manager, etc.).
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import PurePosixPath

log = logging.getLogger("open_agent_tag.webhook")

REVIEW_LABEL = "open-agent-tag-review"
DESCRIPTION_UPDATE_LABEL = "open-agent-tag-description-update"
TITLE_UPDATE_LABEL = "open-agent-tag-title-update"
SLASH_COMMAND = "/open-agent-tag"


MENTION_TRIGGER = "@open-agent-tag"


def _is_agent_mentioned(comment_body: str, bot_username: str) -> bool:
    """Check if Open Agent Tag is invoked via @open-agent-tag or /open_agent_tag.

    Matches:
      - @open-agent-tag            (simple mention)
      - /open-agent-tag            (slash command, must be start of line or after whitespace)
    """
    if MENTION_TRIGGER in comment_body:
        return True
    if re.search(r"(?:^|\s)/open-agent-tag(?:\s|$)", comment_body, re.MULTILINE):
        return True
    return False


def _strip_agent_trigger(comment_body: str, bot_username: str) -> str:
    """Remove Open Agent Tag trigger from comment body to get the user's actual request."""
    text = comment_body
    text = text.replace(MENTION_TRIGGER, "")
    text = re.sub(r"(?:^|\s)/open-agent-tag(?:\s|$)", " ", text, flags=re.MULTILINE)
    return text.strip()


# ── Workflow Run (release notes) ──────────────────────────────────────


async def handle_workflow_run(payload: dict, deps: dict) -> dict:
    """Handle workflow_run events — trigger release notes on staging deploy."""
    action = payload.get("action", "")
    conclusion = payload.get("workflow_run", {}).get("conclusion", "")
    if action != "completed" or conclusion != "success":
        return {"status": "ignored", "reason": "not successful completion"}

    workflow_run = payload["workflow_run"]
    workflow_path = workflow_run.get("path", "")
    workflow_filename = PurePosixPath(workflow_path).name
    repo_full_name = payload.get("repository", {}).get("full_name", "")
    run_id = workflow_run.get("id")

    log.info(
        "Received workflow_run event: repo=%s workflow=%s run_id=%s",
        repo_full_name,
        workflow_filename,
        run_id,
    )

    config = deps.get("config")
    github_client = deps.get("github_client")
    release_notes_generator = deps.get("release_notes_generator")

    if not config or not github_client or not release_notes_generator:
        log.warning("Release notes dependencies not configured — ignoring webhook")
        return {"status": "ignored", "reason": "not configured"}

    match = _match_workflow(config.repos, repo_full_name, workflow_filename, github_client)
    if not match:
        return {"status": "ignored", "reason": "no matching staging workflow"}

    repo_name, app_name = match

    release_tag = workflow_run.get("head_branch", "")
    if not release_tag or release_tag == "main":
        log.info("Skipping release notes: head_branch='%s' for run %d", release_tag, run_id)
        return {"status": "ignored", "reason": "no valid release tag in head_branch"}

    log.info("Triggering release notes: repo=%s app=%s tag=%s", repo_name, app_name, release_tag)

    asyncio.create_task(
        _generate_release_notes_bg(release_notes_generator, repo_name, release_tag, app_name),
    )

    return {"status": "accepted", "repo": repo_name, "tag": release_tag}


def _match_workflow(repos, repo_full_name, workflow_filename, github_client):
    """Match a webhook's workflow to a repo + optional app from config.

    Returns (repo_name, app_name | None) or None if no match.
    """
    friendly_name = github_client.resolve_by_slug(repo_full_name)
    if not friendly_name:
        return None

    for repo in repos:
        if repo.name != friendly_name:
            continue
        cl = repo.changelog
        if not cl or not cl.enabled:
            continue
        if cl.staging_workflow and cl.staging_workflow == workflow_filename:
            return (repo.name, None)
        for app in cl.apps:
            if app.staging_workflow == workflow_filename:
                return (repo.name, app.name)

    return None


async def _generate_release_notes_bg(generator, repo_name, tag, app_name):
    """Background wrapper that catches all exceptions."""
    try:
        result = await generator.generate_for_deploy(repo_name, tag, app_name)
        log.info("Release notes result for %s %s: %s", app_name or repo_name, tag, result[:200])
    except Exception:
        log.exception("Release notes generation failed for %s %s", app_name or repo_name, tag)


# ── Pull Request ──────────────────────────────────────────────────────


async def handle_pull_request(payload: dict, deps: dict) -> dict:
    """Handle pull_request events — trigger review on open-agent-tag-review label."""
    action = payload.get("action", "")
    pr = payload.get("pull_request", {})
    repo_full_name = payload.get("repository", {}).get("full_name", "")
    sender_login = payload.get("sender", {}).get("login")

    github_client = deps.get("github_client")
    if not github_client:
        return {"status": "ignored", "reason": "no github client"}

    # Resolve to friendly name — ignore repos not in repos.yaml
    repo_name = github_client.resolve_by_slug(repo_full_name)
    if not repo_name:
        return {"status": "ignored", "reason": "repo not configured"}

    pr_number = pr.get("number")
    labels = {lbl["name"] for lbl in pr.get("labels", [])}
    has_review_label = REVIEW_LABEL in labels
    has_description_label = DESCRIPTION_UPDATE_LABEL in labels
    has_title_label = TITLE_UPDATE_LABEL in labels
    head_sha = pr.get("head", {}).get("sha", "")

    log.info(
        "PR event: action=%s repo=%s pr=#%s labels=%s sender=%s",
        action, repo_name, pr_number, labels, sender_login,
    )

    # Handle content update labels — check the specific label that was just added
    added_label = payload.get("label", {}).get("name", "")
    if action == "labeled" and added_label == DESCRIPTION_UPDATE_LABEL:
        asyncio.create_task(
            _trigger_content_update_bg(deps, repo_name, pr_number, update="description")
        )
        return {"status": "accepted", "action": "description_update_triggered"}

    if action == "labeled" and added_label == TITLE_UPDATE_LABEL:
        asyncio.create_task(
            _trigger_content_update_bg(deps, repo_name, pr_number, update="title")
        )
        return {"status": "accepted", "action": "title_update_triggered"}

    review_session_manager = deps.get("review_session_manager")
    if not review_session_manager:
        return {"status": "ignored", "reason": "review manager not configured"}

    if action in ("opened", "reopened", "labeled"):
        if not has_review_label:
            return {"status": "ignored", "reason": "no open-agent-tag-review label"}
        # Trigger new review — pass sender_login for user resolution
        asyncio.create_task(
            _trigger_review_bg(deps, repo_name, pr_number, head_sha, sender_login=sender_login)
        )
        return {"status": "accepted", "action": "review_triggered"}

    elif action == "synchronize":
        # New commits pushed to PR
        if not has_review_label:
            return {"status": "ignored", "reason": "no open-agent-tag-review label"}

        session_key = f"{repo_name}:{pr_number}"
        if review_session_manager.is_active(session_key):
            # Review in progress — queue the new SHA for re-review
            review_session_manager.enqueue_sync_event(session_key, head_sha)
            log.info("Queued sync SHA %s for active review %s", head_sha[:8], session_key)
            return {"status": "accepted", "action": "sync_queued"}
        else:
            # No active review — start fresh — sender is the person who pushed
            asyncio.create_task(
                _trigger_review_bg(deps, repo_name, pr_number, head_sha, sender_login=sender_login)
            )
            return {"status": "accepted", "action": "review_triggered"}

    elif action == "unlabeled":
        removed_label = payload.get("label", {}).get("name", "")
        if removed_label == REVIEW_LABEL:
            session_key = f"{repo_name}:{pr_number}"
            review_session_manager.end_session(session_key)
            log.info("Review label removed — ended session %s", session_key)
            return {"status": "accepted", "action": "review_cancelled"}

    return {"status": "ignored", "reason": f"unhandled action: {action}"}


async def _trigger_review_bg(
    deps: dict,
    repo_name: str,
    pr_number: int,
    head_sha: str,
    *,
    sender_login: str | None = None,
):
    """Background task to run a full PR review."""
    try:
        from open_agent_tag.infra.review_session import trigger_webhook_review
        await trigger_webhook_review(
            deps, repo_name, pr_number, head_sha, sender_login=sender_login,
        )
    except Exception:
        log.exception("Review failed for %s PR #%s", repo_name, pr_number)


async def _trigger_content_update_bg(
    deps: dict,
    repo_name: str,
    pr_number: int,
    update: str,
):
    """Background task to generate and update PR title or description.

    Args:
        update: "title" or "description" — controls which field gets updated.
    """
    label = TITLE_UPDATE_LABEL if update == "title" else DESCRIPTION_UPDATE_LABEL
    try:
        services = deps["services"]
        github_client = deps.get("github_client")
        gen = services.pr_content_generator

        if not github_client or not gen:
            log.warning("%s update skipped — missing dependencies", update)
            return

        diff = await github_client.get_pr_diff(repo_name, pr_number)
        pr_raw = await github_client.get_pr_raw(repo_name, pr_number) or {}

        result = await gen.generate(
            diff=diff,
            current_title=pr_raw.get("title", ""),
            current_description=pr_raw.get("body", ""),
            author=pr_raw.get("user", {}).get("login", ""),
            head_branch=pr_raw.get("head", {}).get("ref", ""),
            base_branch=pr_raw.get("base", {}).get("ref", ""),
            file_count=pr_raw.get("changed_files", 0),
            additions=pr_raw.get("additions", 0),
            deletions=pr_raw.get("deletions", 0),
        )

        if update == "title":
            await github_client.update_pr(repo_name, pr_number, title=result["title"])
        else:
            await github_client.update_pr(repo_name, pr_number, body=result["description"])

        await github_client.remove_label(repo_name, pr_number, label)

        log.info(
            "%s updated for %s PR #%s",
            update.capitalize(), repo_name, pr_number,
        )
    except Exception:
        log.exception("%s update failed for %s PR #%s", update.capitalize(), repo_name, pr_number)


# ── PR Review Comment ─────────────────────────────────────────────────


async def handle_pr_review_comment(payload: dict, deps: dict) -> dict:
    """Handle pull_request_review_comment events — respond when @mentioned or learn from replies."""
    action = payload.get("action", "")
    if action != "created":
        return {"status": "ignored", "reason": "not a new comment"}

    bot_username = deps.get("bot_username", "")
    if not bot_username:
        return {"status": "ignored", "reason": "bot username not configured"}

    comment = payload.get("comment", {})
    comment_body = comment.get("body", "")
    comment_author = comment.get("user", {}).get("login", "")

    # Check if this is a reply to a Open Agent Tag-authored comment (feedback learning)
    in_reply_to = comment.get("in_reply_to_id")
    if in_reply_to and comment_author != bot_username:
        # This is a human replying to a comment thread — check if the original was Open Agent Tag's
        asyncio.create_task(
            _handle_review_feedback_bg(
                deps, payload, comment, in_reply_to,
            )
        )
        # Don't return early — still check for @mention below

    if not _is_agent_mentioned(comment_body, bot_username):
        if in_reply_to and comment_author != bot_username:
            # Already dispatched feedback handler above
            return {"status": "accepted", "action": "feedback_processing"}
        return {"status": "ignored", "reason": "not mentioned"}

    repo_full_name = payload.get("repository", {}).get("full_name", "")
    github_client = deps.get("github_client")
    if not github_client:
        return {"status": "ignored", "reason": "no github client"}

    repo_name = github_client.resolve_by_slug(repo_full_name)
    if not repo_name:
        return {"status": "ignored", "reason": "repo not configured"}

    pr_number = payload.get("pull_request", {}).get("number")
    comment_id = comment.get("id")
    file_path = comment.get("path", "")
    line = comment.get("line") or comment.get("original_line")
    diff_hunk = comment.get("diff_hunk", "")

    log.info(
        "Review comment mention: repo=%s pr=#%s comment=%s file=%s",
        repo_name, pr_number, comment_id, file_path,
    )

    asyncio.create_task(
        _handle_comment_bg(
            deps, repo_name, pr_number, comment_id, comment_body,
            file_path=file_path, line=line, diff_hunk=diff_hunk,
        )
    )

    return {"status": "accepted", "action": "comment_processing"}


# ── Issue Comment (PR general comment) ────────────────────────────────


async def handle_issue_comment(payload: dict, deps: dict) -> dict:
    """Handle issue_comment events — only for PR comments when @mentioned."""
    action = payload.get("action", "")
    if action != "created":
        return {"status": "ignored", "reason": "not a new comment"}

    # Only process PR comments (issues with pull_request field)
    issue = payload.get("issue", {})
    if "pull_request" not in issue:
        return {"status": "ignored", "reason": "not a PR comment"}

    bot_username = deps.get("bot_username", "")
    if not bot_username:
        return {"status": "ignored", "reason": "bot username not configured"}

    comment = payload.get("comment", {})
    comment_body = comment.get("body", "")

    if not _is_agent_mentioned(comment_body, bot_username):
        return {"status": "ignored", "reason": "not mentioned"}

    repo_full_name = payload.get("repository", {}).get("full_name", "")
    github_client = deps.get("github_client")
    if not github_client:
        return {"status": "ignored", "reason": "no github client"}

    repo_name = github_client.resolve_by_slug(repo_full_name)
    if not repo_name:
        return {"status": "ignored", "reason": "repo not configured"}

    pr_number = issue.get("number")
    comment_id = comment.get("id")

    log.info(
        "Issue comment mention: repo=%s pr=#%s comment=%s",
        repo_name, pr_number, comment_id,
    )

    asyncio.create_task(
        _handle_comment_bg(
            deps, repo_name, pr_number, comment_id, comment_body,
        )
    )

    return {"status": "accepted", "action": "comment_processing"}


async def _handle_comment_bg(
    deps: dict,
    repo_name: str,
    pr_number: int,
    comment_id: int,
    comment_body: str,
    *,
    file_path: str = "",
    line: int | None = None,
    diff_hunk: str = "",
):
    """Background task to handle a @mention comment."""
    try:
        from open_agent_tag.infra.comment_handler import address_pr_comment
        await address_pr_comment(
            deps=deps,
            repo_name=repo_name,
            pr_number=pr_number,
            comment_id=comment_id,
            comment_body=comment_body,
            file_path=file_path,
            line=line,
            diff_hunk=diff_hunk,
        )
    except Exception:
        log.exception(
            "Comment handling failed for %s PR #%s comment %s",
            repo_name, pr_number, comment_id,
        )


# ── Review Feedback Learning ──────────────────────────────────────────


async def _handle_review_feedback_bg(
    deps: dict,
    payload: dict,
    reply_comment: dict,
    in_reply_to_id: int,
):
    """Background task to process feedback on Open Agent Tag review comments.

    When a human replies to a Open Agent Tag-authored review comment, this extracts
    the feedback and triggers the review-feedback-learner agent to learn from it.
    The learning is stored in the review_preference DB table and memory.
    """
    try:
        bot_username = deps.get("bot_username", "")
        github_client = deps.get("github_client")
        if not github_client:
            return

        repo_full_name = payload.get("repository", {}).get("full_name", "")
        repo_name = github_client.resolve_by_slug(repo_full_name)
        if not repo_name:
            return

        pr_number = payload.get("pull_request", {}).get("number")
        reply_body = reply_comment.get("body", "")
        reply_author = reply_comment.get("user", {}).get("login", "")
        file_path = reply_comment.get("path", "")
        line = reply_comment.get("line") or reply_comment.get("original_line")

        # Fetch the original comment to check if it was authored by Open Agent Tag
        original_comment = await github_client.get_review_comment(
            repo_name, in_reply_to_id
        )
        if not original_comment:
            log.debug("Could not fetch original comment %d", in_reply_to_id)
            return

        original_author = original_comment.get("user", {}).get("login", "")
        if original_author != bot_username:
            log.debug(
                "Original comment %d not by Open Agent Tag (author=%s), skipping feedback",
                in_reply_to_id, original_author,
            )
            return

        original_body = original_comment.get("body", "")

        log.info(
            "Review feedback detected: repo=%s pr=#%s by=%s on_comment=%d",
            repo_name, pr_number, reply_author, in_reply_to_id,
        )

        # Trigger the review-feedback-learner agent
        from open_agent_tag.infra.review_feedback import process_review_feedback

        await process_review_feedback(
            deps=deps,
            repo_name=repo_name,
            pr_number=pr_number,
            original_finding=original_body,
            feedback_text=reply_body,
            feedback_author=reply_author,
            file_path=file_path,
            line=line,
        )

    except Exception:
        log.exception(
            "Review feedback processing failed for comment %d",
            in_reply_to_id,
        )


# ── Push ──────────────────────────────────────────────────────────────


async def handle_push(payload: dict, deps: dict) -> dict:
    """Handle push events — auto-sync repos on push to default branch."""
    ref = payload.get("ref", "")
    repo_full_name = payload.get("repository", {}).get("full_name", "")

    github_client = deps.get("github_client")
    repo_manager = deps.get("repo_manager")
    config = deps.get("config")

    if not github_client or not repo_manager or not config:
        return {"status": "ignored", "reason": "not configured"}

    repo_name = github_client.resolve_by_slug(repo_full_name)
    if not repo_name:
        return {"status": "ignored", "reason": "repo not configured"}

    # Find the repo config to check its default branch
    repo_config = None
    for r in config.repos:
        if r.name == repo_name:
            repo_config = r
            break

    if not repo_config:
        return {"status": "ignored", "reason": "repo config not found"}

    expected_ref = f"refs/heads/{repo_config.branch}"
    if ref != expected_ref:
        return {"status": "ignored", "reason": f"push to {ref}, not {expected_ref}"}

    log.info("Push to default branch detected: repo=%s ref=%s — syncing", repo_name, ref)

    # Fire-and-forget — webhook returns immediately
    asyncio.create_task(_sync_repo_bg(repo_manager, repo_name))

    return {"status": "accepted", "action": "repo_sync_triggered"}


async def _sync_repo_bg(repo_manager, repo_name: str):
    """Background task to sync a single repo."""
    try:
        await repo_manager.sync_repo(repo_name)
        log.info("Auto-synced repo %s after push", repo_name)
    except Exception:
        log.exception("Auto-sync failed for repo %s", repo_name)
