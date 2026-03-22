"""Data models for PR review quality evaluation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Difficulty(str, Enum):
    EASY = "easy"
    BEGINNER = "beginner"
    MEDIUM = "medium"
    ADVANCED = "advanced"
    GOATED = "goated"
    ABSOLUTELY_GOATED = "absolutely_goated"


class ReviewAgent(str, Enum):
    CODE_QUALITY = "code-quality-reviewer"
    SECURITY = "security-reviewer"
    TEST_COVERAGE = "test-coverage-reviewer"
    CONTEXT = "context-reviewer"


@dataclass
class ExpectedBug:
    """A bug the reviewer SHOULD find."""

    file: str
    description: str
    severity: str  # bug, security, warning
    line_range: tuple[int, int] | None = None


@dataclass
class KnownClean:
    """Correct code — flagging it is a false positive."""

    file: str
    description: str
    line_range: tuple[int, int] | None = None


@dataclass
class ReviewScenario:
    """A single test scenario for evaluating review quality."""

    name: str
    description: str
    language: str
    difficulty: Difficulty
    target_agents: list[ReviewAgent]
    diff: str
    full_files: dict[str, str]
    expected_bugs: list[ExpectedBug] = field(default_factory=list)
    known_clean: list[KnownClean] = field(default_factory=list)
    pr_title: str = ""
    pr_description: str = ""


@dataclass
class EvalResult:
    """Result of evaluating a single scenario."""

    scenario_name: str
    agent: str
    true_positives: list[str]  # descriptions of correctly found bugs
    false_negatives: list[str]  # descriptions of missed bugs
    false_positives: list[str]  # descriptions of noise findings on clean code
    severity_mismatches: list[str]  # wrong severity assignments
    agent_output: str  # raw agent text (prose or JSON)
    judge_reasoning: str  # LLM judge's explanation

    @property
    def precision(self) -> float:
        tp = len(self.true_positives)
        fp = len(self.false_positives)
        return tp / (tp + fp) if (tp + fp) > 0 else 1.0

    @property
    def recall(self) -> float:
        tp = len(self.true_positives)
        fn = len(self.false_negatives)
        return tp / (tp + fn) if (tp + fn) > 0 else 1.0

    @property
    def passed(self) -> bool:
        """Strict pass: no false negatives AND no false positives."""
        return len(self.false_negatives) == 0 and len(self.false_positives) == 0

    @property
    def passed_balanced(self) -> bool:
        """Balanced pass: no false negatives, precision >= 50%.

        Tolerates borderline false positives (low-severity suggestions on clean
        code that aren't factually wrong) while still failing on egregious noise.
        """
        return len(self.false_negatives) == 0 and self.precision >= 0.5
