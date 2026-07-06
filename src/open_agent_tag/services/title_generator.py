"""LLM-powered conversation title generation using Claude Haiku.

Generates a concise title after the first user↔assistant exchange.
Designed to be called inline (before SSE [DONE]) for web/desktop conversations.
"""

from __future__ import annotations

import asyncio

import anthropic
import structlog

log = structlog.get_logger("open_agent_tag.services.title_generator")

_TITLE_PROMPT = """\
Generate a concise conversation title (max 6 words) that captures the main topic.

User message:
{user_message}

Assistant response (first 500 chars):
{assistant_excerpt}

Rules:
- Return ONLY the title text, nothing else
- No quotes, no prefixes, no punctuation at the end
- Max 6 words
- Be specific, not generic"""

_MAX_EXCERPT_LEN = 500
_TIMEOUT_SECONDS = 5.0
_MAX_TITLE_LEN = 100


class TitleGenerator:
    """Generates short conversation titles via a fast LLM (Haiku)."""

    def __init__(self, api_key: str, model: str) -> None:
        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model

    async def generate(self, user_message: str, assistant_response: str) -> str:
        """Generate a conversation title from the first exchange.

        Returns a title string. On any failure, returns a truncated version
        of the user message as a fallback.
        """
        fallback = user_message[:49].strip()
        if len(user_message) > 50:
            fallback += "..."

        try:
            excerpt = assistant_response[:_MAX_EXCERPT_LEN]
            prompt = _TITLE_PROMPT.format(
                user_message=user_message[:_MAX_EXCERPT_LEN],
                assistant_excerpt=excerpt,
            )

            response = await asyncio.wait_for(
                self._client.messages.create(
                    model=self._model,
                    max_tokens=30,
                    messages=[{"role": "user", "content": prompt}],
                ),
                timeout=_TIMEOUT_SECONDS,
            )

            title = response.content[0].text.strip()
            # Sanitize: remove quotes, limit length
            title = title.strip("\"'")
            if len(title) > _MAX_TITLE_LEN:
                title = title[:_MAX_TITLE_LEN]

            if not title:
                return fallback

            log.info("title_generator.success", title=title, model=self._model)
            return title

        except asyncio.TimeoutError:
            log.warning("title_generator.timeout", model=self._model)
            return fallback
        except Exception:
            log.exception("title_generator.error", model=self._model)
            return fallback
