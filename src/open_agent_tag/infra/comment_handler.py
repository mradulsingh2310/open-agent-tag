"""PR comment @mention handler.

When the bot is @mentioned in a PR review comment or issue comment,
this module processes the request: either generates an explanation
and replies directly, or creates a worktree to make code changes.
"""

from __future__ import annotations

import logging

from open_agent_tag.agents.events import Result, TextDelta
from open_agent_tag.agents.runner import run_agent
from open_agent_tag.common.flags import MessageFlags
from open_agent_tag.infra.webhook_handlers import _strip_agent_trigger

log = logging.getLogger("open_agent_tag.comment_handler")


async def address_pr_comment(
    *,
    deps: dict,
    repo_name: str,
    pr_number: int,
    comment_id: int,
    comment_body: str,
    file_path: str = "",
    line: int | None = None,
    diff_hunk: str = "",
) -> None:
    """Handle a @mention in a PR comment.

    Strips the bot mention, runs the main agent with the comment context,
    and replies to the comment thread.
    """
    bot_username = deps.get("bot_username", "")
    github_client = deps.get("github_client")
    services = deps["services"]

    if not github_client:
        log.warning("No GitHub client — cannot handle comment")
        return

    # Strip the trigger (@mention or /open-agent-tag) to get the user's actual request
    user_request = _strip_agent_trigger(comment_body, bot_username)
    if not user_request:
        user_request = "Please help with this code."

    # Build context for the agent
    context_parts = [
        f"A developer mentioned you in a comment on PR #{pr_number} in repo '{repo_name}'.",
        f"\n**Their request:** {user_request}",
    ]
    if file_path:
        context_parts.append(f"\n**File:** `{file_path}`")
    if line:
        context_parts.append(f"**Line:** {line}")
    if diff_hunk:
        context_parts.append(f"\n**Diff context:**\n```\n{diff_hunk}\n```")

    context_parts.append(
        "\n**Instructions:**\n"
        "- If the developer is asking for an explanation or asking a question, "
        "respond with a clear, concise answer.\n"
        "- If they are requesting a code fix, use the available tools to read "
        "the relevant code, understand the issue, and provide a specific solution.\n"
        "- Reply with your response — it will be posted as a comment reply."
    )

    prompt = "\n".join(context_parts)
    flags = MessageFlags(raw_query=prompt)

    log.info(
        "Handling comment %s on %s PR #%s: %s",
        comment_id, repo_name, pr_number, user_request[:100],
    )

    try:
        response_parts: list[str] = []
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
            session_id=f"comment_{repo_name}_{pr_number}_{comment_id}",
        ):
            if isinstance(event, TextDelta) and not event.subagent_name:
                response_parts.append(event.text)

        response_text = "".join(response_parts)

        if not response_text:
            response_text = "I processed your request but didn't generate a response. Please try again with more details."

        # Post reply to the comment
        reply = await github_client.reply_to_review_comment(
            repo_name, pr_number, comment_id, response_text,
        )
        log.info("Replied to comment %s: %s", comment_id, reply)

    except Exception:
        log.exception("Failed to handle comment %s on %s PR #%s", comment_id, repo_name, pr_number)
        try:
            await github_client.reply_to_review_comment(
                repo_name, pr_number, comment_id,
                "Sorry, I encountered an error processing your request. Please try again.",
            )
        except Exception:
            log.exception("Failed to post error reply")
