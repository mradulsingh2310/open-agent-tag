"""The ask_user_question MCP tool — kept as a native tool due to its complex schema.

This is registered directly on the MCP server (not routed through call_tool)
because the deeply nested schema benefits from full JSON Schema validation.
"""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import tool

from open_agent_tag.common.context import (
    current_conversation_id,
    current_question_emitter,
    current_slack_context,
    current_thread_ts,
)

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

        from open_agent_tag.handlers.question_blocks import build_question_preview_blocks
        from open_agent_tag.handlers.question_registry import QuestionRegistry

        _log = logging.getLogger("open_agent_tag.mcp.ask_user_question")

        slack_ctx = current_slack_context.get()

        if slack_ctx is None:
            # Web/desktop path — emit SSE event and wait for answer via REST
            question_emitter = current_question_emitter.get()
            conv_id = current_conversation_id.get()

            _log.info(
                "web path: question_emitter=%s, conv_id=%s",
                "SET" if question_emitter is not None else "NONE",
                conv_id,
            )

            if question_emitter is None or conv_id is None:
                return {
                    "content": [
                        {
                            "type": "text",
                            "text": "Error: No Slack or web context available. Cannot post questions.",
                        }
                    ]
                }

            questions = args.get("questions", [])
            if not questions:
                return {"content": [{"type": "text", "text": "Error: No questions provided."}]}

            registry = QuestionRegistry.get_instance()
            pq = registry.register(
                thread_ts=str(conv_id),
                questions=questions,
                channel="web",
            )

            # Emit SSE event so the frontend shows the question popup
            _log.info("calling question_emitter for conv_id=%s, %d questions", conv_id, len(questions))
            await question_emitter(questions, str(conv_id))
            _log.info("question_emitter returned successfully")

            # Block until user answers or 5 min timeout
            pq = await registry.wait_for_answer(str(conv_id), timeout=300)

            if pq is None:
                return {
                    "content": [
                        {
                            "type": "text",
                            "text": "The questions timed out. Continue with your best judgment.",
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

        # Slack path — post interactive message with modal trigger
        thread_ts = current_thread_ts.get()

        questions = args.get("questions", [])
        if not questions:
            return {"content": [{"type": "text", "text": "Error: No questions provided."}]}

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
                metadata={
                    "event_type": "open_agent_tag_pending_question",
                    "event_payload": {"questions": questions},
                },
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

        # Stop the active stream before blocking on user input — otherwise
        # Slack's streaming API will time out while we wait for the answer.
        from open_agent_tag.handlers.stream_manager import StreamSession, current_stream

        stream = current_stream.get()
        if stream and stream.is_active:
            await stream.stop_for_pause()
            current_stream.set(None)

        pq = await registry.wait_for_answer(thread_ts)

        # Restart the stream so subsequent tool activity has a fresh card.
        if slack_ctx is not None:
            new_stream = StreamSession(
                slack_ctx.client,
                slack_ctx.channel,
                thread_ts,
                recipient_team_id=slack_ctx.recipient_team_id,
                recipient_user_id=slack_ctx.recipient_user_id,
            )
            started = await new_stream.start("plan")
            if started:
                current_stream.set(new_stream)
                await new_stream.update_plan_title("Continuing...")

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
