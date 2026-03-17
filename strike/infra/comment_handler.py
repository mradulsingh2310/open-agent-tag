"""PR comment @mention handler.

When the bot is @mentioned in a PR review comment or issue comment,
this module processes the request: either generates an explanation
and replies directly, or creates a worktree to make code changes.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiohttp import web

log = logging.getLogger("strike.comment_handler")


async def address_pr_comment(
    *,
    app: web.Application,
    repo_name: str,
    pr_number: int,
    comment_id: int,
    comment_body: str,
    file_path: str = "",
    line: int | None = None,
    diff_hunk: str = "",
) -> None:
    """Handle a @mention in a PR comment.

    Strips the bot mention, runs a Claude agent with the comment context,
    and replies to the comment thread.
    """
    bot_username = app.get("bot_username", "")
    github_client = app.get("github_client")
    worktree_manager = app.get("worktree_manager")
    git_ops = app.get("git_ops")
    mcp_server = app.get("mcp_server")

    if not github_client:
        log.warning("No GitHub client — cannot handle comment")
        return

    # Strip the @mention to get the user's actual request
    user_request = comment_body.replace(f"@{bot_username}", "").strip()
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

    log.info(
        "Handling comment %s on %s PR #%s: %s",
        comment_id, repo_name, pr_number, user_request[:100],
    )

    # Run the agent and collect the response
    try:
        from claude_agent_sdk import ClaudeSDKClient, ClaudeAgentOptions
        from claude_agent_sdk.types import TextBlock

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
            ],
            mcp_servers={"strike": mcp_server} if mcp_server else {},
        )

        response_text = ""
        async with ClaudeSDKClient(options) as client:
            async for message in client.receive_messages():
                # Collect the final text response
                if hasattr(message, "content"):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            response_text = block.text

        if not response_text:
            response_text = "I processed your request but didn't generate a response. Please try again with more details."

        # Post reply to the comment
        reply = await github_client.reply_to_review_comment(
            repo_name, pr_number, comment_id, response_text,
        )
        log.info("Replied to comment %s: %s", comment_id, reply)

    except Exception:
        log.exception("Failed to handle comment %s on %s PR #%s", comment_id, repo_name, pr_number)
        # Try to post an error reply
        try:
            await github_client.reply_to_review_comment(
                repo_name, pr_number, comment_id,
                "Sorry, I encountered an error processing your request. Please try again.",
            )
        except Exception:
            log.exception("Failed to post error reply")
