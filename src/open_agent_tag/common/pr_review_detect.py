"""Detect PR review intent in user messages.

Matches patterns like:
  - "Review this PR: https://github.com/org/repo/pull/123 in depth"
  - "review PR #573"
  - "review this pull request"
  - GitHub PR URL + "review" anywhere in the message
"""

from __future__ import annotations

import re

_GITHUB_PR_URL_RE = re.compile(
    r"https?://github\.com/[\w.\-]+/[\w.\-]+/pull/\d+",
    re.IGNORECASE,
)

_REVIEW_PR_PHRASES = re.compile(
    r"review\s+(?:this\s+)?(?:PR|pull\s+request)(?:\s+#?\d+)?",
    re.IGNORECASE,
)


def detect_pr_review(query: str) -> bool:
    """Return True if *query* expresses PR review intent."""
    has_review = bool(re.search(r"\breview\b", query, re.IGNORECASE))
    has_pr_url = bool(_GITHUB_PR_URL_RE.search(query))

    # GitHub PR URL + "review" anywhere in the message
    if has_review and has_pr_url:
        return True

    # "review PR #N" / "review this PR" / "review pull request"
    if _REVIEW_PR_PHRASES.search(query):
        return True

    return False
