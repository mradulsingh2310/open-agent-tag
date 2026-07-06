"""RLM (Recursive Language Model) reader — processes large text with focused queries."""

from __future__ import annotations

import dspy


class RLMReader:
    """Wraps DSPy's RLM to extract targeted answers from large tool outputs."""

    def __init__(self, model: str = "anthropic/claude-haiku-4-5-20251001"):
        self._lm = dspy.LM(model)

    async def process(self, large_text: str, query: str) -> str:
        with dspy.context(lm=self._lm):
            rlm = dspy.RLM(
                "context, query -> answer: str",
                max_iterations=10,
                max_llm_calls=20,
                sub_lm=self._lm,
            )
            result = await rlm.aforward(context=large_text, query=query)
            return result.answer
