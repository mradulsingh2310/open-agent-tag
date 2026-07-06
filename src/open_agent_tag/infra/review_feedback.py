"""Process review feedback — extract corrections from human replies to Open Agent Tag comments.

When a human replies to a Open Agent Tag review comment on GitHub, this module
determines whether the reply is a correction (Open Agent Tag was wrong), agreement,
or context addition, and updates review preferences accordingly.
"""

from __future__ import annotations

import logging

from claude_agent_sdk import ClaudeAgentOptions, query
from claude_agent_sdk.types import AssistantMessage, ResultMessage, TextBlock

from open_agent_tag.agents.review_definitions import REVIEW_FEEDBACK_LEARNER

log = logging.getLogger("open_agent_tag.review_feedback")


async def process_review_feedback(
    deps: dict,
    repo_name: str,
    pr_number: int,
    original_finding: str,
    feedback_text: str,
    feedback_author: str,
    file_path: str = "",
    line: int | None = None,
) -> None:
    """Analyze feedback on a Open Agent Tag review comment and learn from it.

    Spawns the review-feedback-learner agent which:
    1. Determines if the feedback is a correction, adjustment, or context
    2. If correction: stores in review_preference DB + memory
    3. Handles conflict resolution if contradicting preferences exist
    """
    agent_def = REVIEW_FEEDBACK_LEARNER

    prompt = (
        f"## Review Feedback Analysis\n\n"
        f"**Repo:** {repo_name}\n"
        f"**PR:** #{pr_number}\n"
        f"**File:** {file_path}\n"
        f"**Line:** {line}\n"
        f"**Feedback Author:** @{feedback_author}\n\n"
        f"### Original Open Agent Tag Finding\n{original_finding}\n\n"
        f"### Human Reply\n{feedback_text}\n\n"
        f"### Instructions\n"
        f"Analyze this feedback and take the appropriate action:\n"
        f"1. If the human is saying Open Agent Tag was WRONG (false positive):\n"
        f"   - Store a review correction via memory_store with "
        f'category="review_correction"\n'
        f"   - Extract the generalizable pattern (not just this specific instance)\n"
        f"2. If the human is saying Open Agent Tag was RIGHT but severity/wording needs adjustment:\n"
        f"   - Note the adjustment for future reviews\n"
        f"3. If the human is adding context (not a correction):\n"
        f"   - No action needed\n\n"
        f"Before storing any correction, check for conflicts via memory_search.\n"
    )

    options = ClaudeAgentOptions(
        model=agent_def.model,
        system_prompt=agent_def.prompt,
        permission_mode="bypassPermissions",
        allowed_tools=agent_def.tools,
    )

    log.info(
        "Processing review feedback: repo=%s pr=#%s author=%s",
        repo_name, pr_number, feedback_author,
    )

    async for message in query(prompt=prompt, options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock):
                    log.debug("Feedback learner output: %s", block.text[:200])
        elif isinstance(message, ResultMessage):
            log.info(
                "Review feedback processed: repo=%s pr=#%s cost=$%.4f turns=%d",
                repo_name, pr_number,
                message.total_cost_usd or 0,
                message.num_turns,
            )
