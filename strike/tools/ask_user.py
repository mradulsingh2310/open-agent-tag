"""The ask_user_question MCP tool — kept as a native tool due to its complex schema.

This is registered directly on the MCP server (not routed through call_tool)
because the deeply nested schema benefits from full JSON Schema validation.
"""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import tool

from strike.common.context import current_thread_ts, current_slack_context


_ASK_SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The question to ask the user.",
                    },
                    "header": {
                        "type": "string",
                        "description": "Short label (max 12 chars) displayed as a chip, e.g. 'Auth method'.",
                    },
                    "options": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {
                                    "type": "string",
                                    "description": "Display text for this option (1-5 words).",
                                },
                                "description": {
                                    "type": "string",
                                    "description": "Explanation of this option.",
                                },
                            },
                            "required": ["label", "description"],
                        },
                        "description": "2-4 options. An 'Other' option is always added automatically.",
                    },
                    "multiSelect": {
                        "type": "boolean",
                        "description": "Allow multiple selections. Default false.",
                        "default": False,
                    },
                },
                "required": ["question", "header", "options"],
            },
            "description": "1-4 questions to ask the user.",
        },
    },
    "required": ["questions"],
}


def build_ask_user_tool():
    """Create and return the ask_user_question tool function."""

    @tool(
        "ask_user_question",
        (
            "Ask the user clarifying questions via interactive Slack UI. "
            "Use this when you need to clarify requirements, get decisions "
            "on implementation choices, or gather user preferences. "
            "Returns the user's answers as JSON."
        ),
        _ASK_SCHEMA,
    )
    async def ask_user_question(args: dict[str, Any]) -> dict[str, Any]:
        import json
        import logging

        from strike.handlers.question_blocks import build_question_preview_blocks
        from strike.handlers.question_registry import QuestionRegistry

        _log = logging.getLogger("strike.mcp.ask_user_question")

        thread_ts = current_thread_ts.get()
        slack_ctx = current_slack_context.get()

        if slack_ctx is None:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": "Error: No Slack context available. Cannot post questions.",
                    }
                ]
            }

        questions = args.get("questions", [])
        if not questions:
            return {
                "content": [{"type": "text", "text": "Error: No questions provided."}]
            }

        # Register PQ early so the button handler can find it immediately
        registry = QuestionRegistry.get_instance()
        pq = registry.register(
            thread_ts=thread_ts,
            questions=questions,
            channel=slack_ctx.channel,
        )

        # Build and post preview message with modal trigger button
        blocks = build_question_preview_blocks(questions, thread_ts)
        try:
            resp = await slack_ctx.client.chat_postMessage(
                channel=slack_ctx.channel,
                thread_ts=thread_ts,
                text="I have some questions for you:",
                blocks=blocks,
            )
            message_ts = resp["ts"]
            pq.message_ts = message_ts
        except Exception as exc:
            _log.error("Failed to post question message: %s", exc)
            registry.remove(thread_ts)
            return {
                "content": [
                    {
                        "type": "text",
                        "text": f"Error posting question to Slack: {exc}",
                    }
                ]
            }
        registry.schedule_reminder(
            thread_ts=thread_ts,
            channel=slack_ctx.channel,
            client=slack_ctx.client,
        )

        pq = await registry.wait_for_answer(thread_ts, timeout=600)

        if pq is None:
            # Timeout — update message to show expired
            try:
                await slack_ctx.client.chat_update(
                    channel=slack_ctx.channel,
                    ts=message_ts,
                    text="Questions expired (no response).",
                    blocks=[
                        {
                            "type": "section",
                            "text": {
                                "type": "mrkdwn",
                                "text": ":hourglass: *Questions expired* — no response within 10 minutes.",
                            },
                        }
                    ],
                )
            except Exception:
                pass
            return {
                "content": [
                    {
                        "type": "text",
                        "text": "The user did not respond within the timeout period. Continue with your best judgment or try a different approach.",
                    }
                ]
            }

        if pq.skipped:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": "The user skipped the questions. Continue with your best judgment.",
                    }
                ]
            }

        return {
            "content": [
                {"type": "text", "text": json.dumps(pq.answers, indent=2)},
            ]
        }

    return ask_user_question
