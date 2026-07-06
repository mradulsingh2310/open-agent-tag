"""Response delivery — short messages inline, long ones as file with LLM summary."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from open_agent_tag.common.formatting.slack import markdown_to_mrkdwn

if TYPE_CHECKING:
    from open_agent_tag.common.config import Settings
    from open_agent_tag.common.cost import CostTracker

log = logging.getLogger("open_agent_tag.delivery")

_SHORT_LIMIT = 4_000


async def deliver_response(
    client,
    channel: str,
    thread_ts: str,
    answer: str,
    extra_blocks: list[dict] | None = None,
    config: "Settings | None" = None,
    cost_tracker: "CostTracker | None" = None,
) -> None:
    """Pick the right delivery tier and send the response.

    * Short (≤ 4 000 chars) — posted as a normal message.
    * Everything else — an LLM-generated summary is posted, and the full
      response is uploaded as a ``response.md`` file.

    If *extra_blocks* is provided (e.g. plan-mode buttons), they are sent
    as a separate message after the response.
    """
    # Convert standard Markdown → Slack mrkdwn before sending
    answer = markdown_to_mrkdwn(answer)
    length = len(answer)

    if length <= _SHORT_LIMIT:
        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text=answer,
        )

    else:
        summary = await _llm_summary(answer, config, cost_tracker)
        if summary:
            await client.chat_postMessage(
                channel=channel,
                thread_ts=thread_ts,
                text=summary,
            )
        await client.files_upload_v2(
            channel=channel,
            thread_ts=thread_ts,
            content=answer,
            filename="response.md",
            title="Full response",
            initial_comment=":page_facing_up: Full response attached below.",
        )

    if extra_blocks:
        await client.chat_postMessage(
            channel=channel,
            thread_ts=thread_ts,
            text="Do you want to implement this plan?",
            blocks=extra_blocks,
        )


async def _llm_summary(
    text: str,
    config: "Settings | None" = None,
    cost_tracker: "CostTracker | None" = None,
) -> str | None:
    """Produce a concise 3-4 line summary of *text* using an LLM call.

    Returns ``None`` when the LLM is unavailable (no config / tracker) or
    when the API call fails — the caller should just send the file without
    a summary message.
    """
    if config is None or cost_tracker is None:
        return None

    try:
        from open_agent_tag.common.cost import TrackedAnthropic

        llm = TrackedAnthropic(
            api_key=config.anthropic_api_key,
            tracker=cost_tracker,
            model_pricing=config.model_pricing,
        )

        prev_phase = cost_tracker._phase
        cost_tracker.set_phase("summary")

        # Cap the input to avoid excessive token usage on very large responses
        preview = text[:12_000] if len(text) > 12_000 else text

        try:
            response = await llm.messages.create(
                model=config.claude_model,
                max_tokens=300,
                messages=[
                    {
                        "role": "user",
                        "content": (
                            "Summarize the following response in 3-4 concise lines. "
                            "Focus on the key points, outcomes, and any actions taken. "
                            "Do NOT use bullet points — write plain sentences.\n\n"
                            f"---\n{preview}\n---"
                        ),
                    }
                ],
            )
            summary = response.content[0].text.strip()
            summary += "\n\n:point_down: _See the full response in the attached file._"
            return summary
        finally:
            cost_tracker.set_phase(prev_phase)

    except Exception:
        log.warning("LLM summary failed; sending file without summary", exc_info=True)
        return None
