"""Tests for src/open_agent_tag/common/pr_review_detect.py."""

from __future__ import annotations

import pytest

from open_agent_tag.common.pr_review_detect import detect_pr_review


class TestDetectPrReview:
    """Positive cases — should detect PR review intent."""

    def test_review_with_github_pr_url(self):
        assert detect_pr_review(
            "Review this PR: https://github.com/org/repo/pull/573 in depth"
        ) is True

    def test_review_pr_number(self):
        assert detect_pr_review("review PR #573") is True

    def test_review_this_pr(self):
        assert detect_pr_review("review this PR") is True

    def test_review_pull_request(self):
        assert detect_pr_review("review this pull request") is True

    def test_review_pr_no_hash(self):
        assert detect_pr_review("review PR 42") is True

    def test_github_url_with_review_anywhere(self):
        assert detect_pr_review(
            "https://github.com/org/repo/pull/100 — can you review it?"
        ) is True

    def test_review_before_url(self):
        assert detect_pr_review(
            "please review https://github.com/acme/web/pull/99"
        ) is True

    def test_case_insensitive(self):
        assert detect_pr_review("REVIEW THIS PR") is True


class TestDetectPrReviewNegative:
    """Negative cases — should NOT detect PR review intent."""

    def test_what_prs_are_open(self):
        assert detect_pr_review("what PRs are open?") is False

    def test_check_pr_diff(self):
        assert detect_pr_review("check this PR diff") is False

    def test_plain_github_url_no_review(self):
        assert detect_pr_review(
            "look at https://github.com/org/repo/pull/573"
        ) is False

    def test_review_without_pr_context(self):
        assert detect_pr_review("review the deployment docs") is False

    def test_empty_string(self):
        assert detect_pr_review("") is False

    def test_pr_status(self):
        assert detect_pr_review("what's the status of PR #42?") is False
