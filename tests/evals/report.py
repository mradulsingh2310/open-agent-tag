"""Pretty-print final eval verdict. Visible with `pytest -sv`."""

from __future__ import annotations

from tests.evals.models import EvalResult

_RED = "\033[31m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_RESET = "\033[0m"


def print_verdict(result: EvalResult) -> None:
    """Print the final pass/fail verdict after agent + judge have run."""
    print(flush=True)
    print(f"{_BOLD}{'═' * 60}{_RESET}", flush=True)
    print(f"{_BOLD}  VERDICT: {result.scenario_name} / {result.agent}{_RESET}", flush=True)
    print(f"{_BOLD}{'═' * 60}{_RESET}", flush=True)

    # Show agent output summary
    if result.agent_output:
        preview = result.agent_output[:500].replace("\n", "\n    ")
        print(f"\n{_DIM}  Agent output preview:{_RESET}", flush=True)
        print(f"    {preview}", flush=True)
        if len(result.agent_output) > 500:
            print(f"    {_DIM}... ({len(result.agent_output)} chars total){_RESET}", flush=True)

    if result.true_positives:
        print(f"\n{_GREEN}  ✓ TRUE POSITIVES ({len(result.true_positives)}):{_RESET}", flush=True)
        for tp in result.true_positives:
            print(f"    + {tp[:120]}", flush=True)

    if result.false_negatives:
        print(f"\n{_RED}  ✗ FALSE NEGATIVES ({len(result.false_negatives)}):{_RESET}", flush=True)
        for fn in result.false_negatives:
            print(f"    MISSED: {fn[:120]}", flush=True)

    if result.false_positives:
        print(f"\n{_RED}  ! FALSE POSITIVES ({len(result.false_positives)}):{_RESET}", flush=True)
        for fp in result.false_positives:
            print(f"    NOISE: {fp[:120]}", flush=True)

    if result.severity_mismatches:
        print(f"\n{_YELLOW}  ~ SEVERITY MISMATCHES ({len(result.severity_mismatches)}):{_RESET}", flush=True)
        for sm in result.severity_mismatches:
            print(f"    {sm[:120]}", flush=True)

    strict_pass = result.passed
    balanced_pass = result.passed_balanced

    if strict_pass:
        status = f"{_GREEN}PASS{_RESET}"
    elif balanced_pass:
        status = f"{_YELLOW}PASS (balanced){_RESET}"
    else:
        status = f"{_RED}FAIL{_RESET}"

    print(flush=True)
    print(
        f"  {_BOLD}{status}  precision={result.precision:.0%}  recall={result.recall:.0%}{_RESET}",
        flush=True,
    )
    print(f"  {_DIM}Judge: {result.judge_reasoning}{_RESET}", flush=True)
    print(f"{_BOLD}{'═' * 60}{_RESET}", flush=True)
    print(flush=True)
