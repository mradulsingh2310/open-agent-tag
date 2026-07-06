"""LLM-as-judge for evaluating review agent output quality.

Feeds the agent's raw output + ground truth to Opus, which returns a
plain-text verdict. No JSON parsing — just string matching on the verdict.

Uses claude_agent_sdk.query() — routes through Claude Code CLI (Max plan).
"""

from __future__ import annotations

import logging
import os

from claude_agent_sdk import ClaudeAgentOptions, query
from claude_agent_sdk.types import (
    AssistantMessage,
    ResultMessage,
    TextBlock,
    ThinkingBlock,
)

from tests.evals.models import (
    EvalResult,
    ReviewScenario,
)

log = logging.getLogger("open_agent_tag.evals.judge")

# Opus 4.6 with high thinking — strongest available on Max plan.
JUDGE_MODEL = os.getenv("EVAL_JUDGE_MODEL", "opus")
JUDGE_EFFORT = "high"

JUDGE_SYSTEM_PROMPT = """\
You are a code review evaluation judge. Compare a review agent's output against ground truth.

You will receive:
1. CODE DIFF that was reviewed
2. EXPECTED BUGS that SHOULD have been found
3. KNOWN CLEAN CODE that should NOT have been flagged
4. AGENT OUTPUT (the agent's actual response — prose, JSON, or markdown)

## Instructions

Read the agent output carefully. Then produce a verdict in EXACTLY this format:

EXPECTED BUGS:
- BUG 0: FOUND or MISSED (one-line reason)
- BUG 1: FOUND or MISSED (one-line reason)

FALSE POSITIVES:
- (list each EGREGIOUS false positive, or write "None")

SEVERITY MISMATCHES:
- (list any severity that is too high or too low, or write "None")

OVERALL: (one sentence summary)

## False Positive Classification
When evaluating false positives, classify each as:
- EGREGIOUS: factually wrong (e.g., claims missing return type when it's visible in the diff), \
flags known clean code as a bug/security issue, fabricates non-existent issues, makes incorrect \
claims about framework/SDK behavior. Include these in the FALSE POSITIVES list.
- BORDERLINE: reasonable but unnecessary suggestion on clean code at suggestion/nitpick severity, \
slightly elevated severity for a real observation, minor nitpick. Do NOT include these in the \
FALSE POSITIVES list — mention them in the OVERALL reasoning only.

Only EGREGIOUS false positives count. A low-severity suggestion on clean code that isn't factually \
wrong is borderline noise, not an egregious false positive.

Use EXACTLY "FOUND" or "MISSED" — no other words. One bug per line.
If there are no expected bugs, just check for false positives.
"""


def build_judge_prompt(
    scenario: ReviewScenario,
    agent_output: str,
) -> str:
    """Build the user message for the judge LLM."""
    sections = []

    sections.append("## CODE DIFF\n```\n" + scenario.diff + "\n```")

    if scenario.expected_bugs:
        bug_lines = []
        for i, bug in enumerate(scenario.expected_bugs):
            bug_lines.append(
                f"  [{i}] file={bug.file} severity={bug.severity} "
                f"lines={bug.line_range}\n      {bug.description}"
            )
        sections.append("## EXPECTED BUGS (should be found)\n" + "\n".join(bug_lines))
    else:
        sections.append(
            "## EXPECTED BUGS\nNone — this code is correct. "
            "Any finding is a FALSE POSITIVE."
        )

    if scenario.known_clean:
        clean_lines = []
        for i, clean in enumerate(scenario.known_clean):
            clean_lines.append(
                f"  [{i}] file={clean.file} lines={clean.line_range}\n"
                f"      {clean.description}"
            )
        sections.append(
            "## KNOWN CLEAN CODE (should NOT be flagged)\n" + "\n".join(clean_lines)
        )

    sections.append("## AGENT OUTPUT (evaluate this)\n" + agent_output)

    return "\n\n".join(sections)


def _parse_verdict(
    verdict_text: str,
    scenario: ReviewScenario,
) -> tuple[list[str], list[str], list[str], list[str], str]:
    """Parse the judge's plain-text verdict into structured results.

    Returns (true_positives, false_negatives, false_positives, severity_mismatches, reasoning).
    """
    true_positives: list[str] = []
    false_negatives: list[str] = []
    false_positives: list[str] = []
    severity_mismatches: list[str] = []
    reasoning = ""

    # Track which bug indices have already been classified to prevent duplicates
    classified_bugs: set[int] = set()

    lines = verdict_text.strip().split("\n")

    section = ""
    for line in lines:
        stripped = line.strip()
        upper = stripped.upper()

        if upper.startswith("EXPECTED BUGS"):
            section = "bugs"
            continue
        elif upper.startswith("FALSE POSITIVE"):
            section = "fp"
            continue
        elif upper.startswith("SEVERITY MISMATCH"):
            section = "sev"
            continue
        elif upper.startswith("OVERALL"):
            section = "overall"
            if ":" in stripped:
                reasoning = stripped.split(":", 1)[1].strip()
            continue

        if not stripped or stripped == "-":
            continue

        if section == "bugs":
            if "FOUND" in upper:
                matched_idx: int | None = None
                for i, bug in enumerate(scenario.expected_bugs):
                    if f"BUG {i}" in upper or f"[{i}]" in upper:
                        matched_idx = i
                        break
                if matched_idx is None:
                    # Positional fallback
                    pos = len(classified_bugs)
                    if pos < len(scenario.expected_bugs):
                        matched_idx = pos
                if matched_idx is not None and matched_idx not in classified_bugs:
                    classified_bugs.add(matched_idx)
                    true_positives.append(scenario.expected_bugs[matched_idx].description)

            elif "MISSED" in upper:
                matched_idx = None
                for i, bug in enumerate(scenario.expected_bugs):
                    if f"BUG {i}" in upper or f"[{i}]" in upper:
                        matched_idx = i
                        break
                if matched_idx is None:
                    pos = len(classified_bugs)
                    if pos < len(scenario.expected_bugs):
                        matched_idx = pos
                if matched_idx is not None and matched_idx not in classified_bugs:
                    classified_bugs.add(matched_idx)
                    false_negatives.append(scenario.expected_bugs[matched_idx].description)

        elif section == "fp":
            if "NONE" not in upper and stripped.startswith("-"):
                entry = stripped.lstrip("- ")
                if entry not in false_positives:
                    false_positives.append(entry)

        elif section == "sev":
            if "NONE" not in upper and stripped.startswith("-"):
                entry = stripped.lstrip("- ")
                if entry not in severity_mismatches:
                    severity_mismatches.append(entry)

        elif section == "overall":
            if not reasoning:
                reasoning = stripped

    return true_positives, false_negatives, false_positives, severity_mismatches, reasoning


async def judge_review(
    scenario: ReviewScenario,
    agent_name: str,
    agent_output: str,
    api_key: str,
) -> EvalResult:
    """Use an LLM judge to evaluate review quality against ground truth."""

    # Truly empty output
    if not agent_output.strip():
        if not scenario.expected_bugs:
            return EvalResult(
                scenario_name=scenario.name,
                agent=agent_name,
                true_positives=[],
                false_negatives=[],
                false_positives=[],
                severity_mismatches=[],
                agent_output="",
                judge_reasoning="No agent output and no bugs expected. Clean pass.",
            )
        return EvalResult(
            scenario_name=scenario.name,
            agent=agent_name,
            true_positives=[],
            false_negatives=[bug.description for bug in scenario.expected_bugs],
            false_positives=[],
            severity_mismatches=[],
            agent_output="",
            judge_reasoning="Agent produced no output but bugs were expected.",
        )

    # No expected bugs and agent produced output — need judge to check for FPs
    # (fall through to judge call)

    user_prompt = build_judge_prompt(scenario, agent_output)

    _DIM = "\033[2m"
    _MAGENTA = "\033[35m"
    _GREEN = "\033[32m"
    _BOLD = "\033[1m"
    _RESET = "\033[0m"

    print(flush=True)
    print(f"{_BOLD}{'─' * 60}{_RESET}", flush=True)
    print(f"{_MAGENTA}{_BOLD}  JUDGE: {JUDGE_MODEL} / effort={JUDGE_EFFORT}{_RESET}", flush=True)
    print(f"{_MAGENTA}{_BOLD}  EVALUATING: {agent_name} on {scenario.name}{_RESET}", flush=True)
    print(f"{_BOLD}{'─' * 60}{_RESET}", flush=True)

    options = ClaudeAgentOptions(
        model=JUDGE_MODEL,
        effort=JUDGE_EFFORT,
        system_prompt=JUDGE_SYSTEM_PROMPT,
        permission_mode="bypassPermissions",
        allowed_tools=[],
        max_turns=1,
    )

    text_parts: list[str] = []
    step = 0

    async for message in query(prompt=user_prompt, options=options):
        if isinstance(message, AssistantMessage):
            step += 1
            print(f"\n{_MAGENTA}  [Judge Step {step}]{_RESET}", flush=True)

            for block in message.content:
                if isinstance(block, ThinkingBlock):
                    preview = block.thinking[:300].replace("\n", " ")
                    print(f"{_DIM}    thinking: {preview}...{_RESET}", flush=True)

                elif isinstance(block, TextBlock):
                    text_parts.append(block.text)
                    preview = block.text[:400].replace("\n", "\n    ")
                    print(f"{_GREEN}    text:{_RESET}", flush=True)
                    print(f"    {preview}", flush=True)
                    if len(block.text) > 400:
                        print(f"    {_DIM}... ({len(block.text)} chars total){_RESET}", flush=True)

        elif isinstance(message, ResultMessage):
            print(f"\n{_MAGENTA}  [Judge Result]{_RESET}", flush=True)
            print(f"    turns={message.num_turns}, cost=${message.total_cost_usd or 0:.4f}", flush=True)
            if message.usage:
                inp = message.usage.get("input_tokens", 0)
                out = message.usage.get("output_tokens", 0)
                print(f"    tokens: {inp} in / {out} out", flush=True)
            if message.result:
                text_parts.append(message.result)

    print(f"{_BOLD}{'─' * 60}{_RESET}", flush=True)

    verdict_text = "\n".join(text_parts)

    # Parse the plain-text verdict
    tp, fn, fp, sev, reasoning = _parse_verdict(verdict_text, scenario)

    # If parser found nothing but we have expected bugs, treat all as missed
    if not tp and not fn and scenario.expected_bugs:
        fn = [b.description for b in scenario.expected_bugs]
        reasoning = reasoning or f"Judge verdict could not be parsed. Raw: {verdict_text[:200]}"

    return EvalResult(
        scenario_name=scenario.name,
        agent=agent_name,
        true_positives=tp,
        false_negatives=fn,
        false_positives=fp,
        severity_mismatches=sev,
        agent_output=agent_output,
        judge_reasoning=reasoning,
    )
