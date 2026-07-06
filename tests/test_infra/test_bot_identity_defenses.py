"""Cross-cutting tests for the bot identity model.

The bot identity protection is built from several layers (see
``coding_agent.txt`` for the full picture). The other test files cover
the **runtime behavior** of each layer in isolation:

  - ``tests/test_services/test_github_git_api.py`` — explicit author/committer
    in ``create_commit``, plus ``merge_branch`` API responses
  - ``tests/test_services/test_git_ops.py`` — ``merge_via_api`` orchestration
  - ``tests/test_agents/test_sdk_hooks.py`` — ``build_git_write_guard`` hook
  - ``tests/integration/test_git_merge_integration.py`` — full local-side flow

What's NOT covered there is the **static configuration** that the runtime
behavior depends on — the Dockerfile git config and the prompt prohibition
text. Those are not Python code, so they have no natural unit-test target,
but they're still part of the contract: if someone "cleans up" the
Dockerfile and removes the fail-loudly signing config, every other test
in the suite would still pass while the protection silently disappears.

This file fills that gap with file-content assertions. The tests are
small but they're the canary that fires when someone removes a defense
without realizing it's load-bearing.
"""

from __future__ import annotations

from pathlib import Path

import pytest

# ── Path helpers ──────────────────────────────────────────────────────────

# tests/test_infra/test_bot_identity_defenses.py → repository root
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent

DOCKERFILE = _REPO_ROOT / "Dockerfile"
CODING_AGENT_PROMPT = _REPO_ROOT / "src" / "open_agent_tag" / "prompts" / "sections" / "coding_agent.txt"
BUG_FIX_TDD_PROMPT = _REPO_ROOT / "src" / "open_agent_tag" / "prompts" / "sections" / "bug_fix_tdd.txt"


# ── Dockerfile defense tests ──────────────────────────────────────────────


class TestDockerfileBotIdentityDefense:
    """The Open Agent Tag Dockerfile bakes a fail-loudly git config into the image
    so that any accidental local ``git commit`` (one that bypasses both
    the MCP tools and the Bash hook) will FAIL with a GPG signing error
    instead of silently producing a wrong-identity commit.

    These tests assert that the protective config is in place and that
    the previous personal-identity config is NOT present.
    """

    @pytest.fixture
    def dockerfile_text(self) -> str:
        assert DOCKERFILE.exists(), f"Dockerfile not found at {DOCKERFILE}"
        return DOCKERFILE.read_text()

    def test_dockerfile_exists(self, dockerfile_text):
        # The fixture itself asserts existence, but having a named test
        # makes the failure obvious in test output.
        assert len(dockerfile_text) > 0

    def test_no_personal_identity_in_git_config(self, dockerfile_text):
        """Regression test for the original bot-attribution bug. The
        Dockerfile must not bake any real human's email into the image.
        If this test fails, someone reverted the fix and PRs are about
        to start being attributed to the wrong person again."""
        forbidden_substrings = (
            "engineer@example.com",
            "Mradul Singh",
            "@example-org.com",  # any other personal email at this domain
        )
        for needle in forbidden_substrings:
            assert needle not in dockerfile_text, (
                f"Personal identity leak in Dockerfile: found {needle!r}. "
                "The git config must use a synthetic bot identity, not a "
                "real human's email/name."
            )

    def test_git_config_uses_synthetic_bot_email(self, dockerfile_text):
        """Whatever email IS in the git config must be a synthetic
        bot/invalid address, not a real domain."""
        # We expect the protective config from the latest patch
        assert 'user.email "open-agent-tag-bot@invalid.local"' in dockerfile_text, (
            "Open Agent Tag Dockerfile must set git user.email to the synthetic "
            "bot address `open-agent-tag-bot@invalid.local`. If you've changed "
            "the address, update this test — but make sure the new "
            "address is also synthetic (e.g. .local TLD or noreply form)."
        )

    def test_git_config_user_name_signals_intent(self, dockerfile_text):
        """The user.name field doubles as a hint for whoever's debugging
        a leak: it must contain the magic string `git_commit MCP tool`
        so that any leaked commit author makes the fix obvious."""
        assert "git_commit MCP tool" in dockerfile_text, (
            "Dockerfile user.name should reference the `git_commit MCP "
            "tool` so that any commit accidentally authored by this "
            "identity in production logs is self-documenting."
        )

    def test_commit_signing_enabled_with_bogus_key(self, dockerfile_text):
        """The fail-loudly mechanism: commit.gpgsign=true with a
        non-existent signing key. Any local `git commit` aborts with
        ``gpg: signing failed: No secret key`` instead of silently
        producing a wrong-identity unsigned commit."""
        assert "commit.gpgsign true" in dockerfile_text, (
            "Dockerfile must enable commit.gpgsign so that local commits "
            "fail loudly with a GPG error instead of silently succeeding."
        )
        assert 'user.signingkey "DOES_NOT_EXIST"' in dockerfile_text, (
            "Dockerfile must set user.signingkey to a value that no real "
            "key matches, so the commit signing step always fails. "
            "DOES_NOT_EXIST is the agreed sentinel — see the comment in "
            "the Dockerfile for the rationale."
        )

    def test_commit_signing_not_disabled(self, dockerfile_text):
        """Belt and suspenders: ensure no later line re-enables an
        unsigned commit path by setting `commit.gpgsign false`. The
        whole defense breaks if signing is disabled anywhere in the
        image."""
        assert "commit.gpgsign false" not in dockerfile_text, (
            "Found `commit.gpgsign false` in Dockerfile — this disables "
            "the fail-loudly defense and allows local commits to silently "
            "succeed. Remove the line."
        )


# ── Prompt defense tests ──────────────────────────────────────────────────


class TestPromptProhibitionStrings:
    """The agent's coding prompt must explicitly tell it not to use
    ``git commit`` / ``git push`` via Bash, and must point at the MCP
    tool alternatives. These prompts are static text files, so we
    assert their content directly.

    Why this matters: the runtime hook (``build_git_write_guard``)
    catches violations after the agent has already attempted them. The
    prompt prevents the agent from attempting them in the first place,
    saving a denied-tool round-trip and reducing token usage. If
    someone "simplifies" the prompt and removes the warning, the
    runtime guard still works but the agent will burn tokens on
    blocked attempts.
    """

    @pytest.fixture
    def coding_agent_text(self) -> str:
        assert CODING_AGENT_PROMPT.exists(), (
            f"Coding agent prompt not found at {CODING_AGENT_PROMPT}"
        )
        return CODING_AGENT_PROMPT.read_text()

    @pytest.fixture
    def bug_fix_tdd_text(self) -> str:
        assert BUG_FIX_TDD_PROMPT.exists(), (
            f"Bug-fix TDD prompt not found at {BUG_FIX_TDD_PROMPT}"
        )
        return BUG_FIX_TDD_PROMPT.read_text()

    # ── coding_agent.txt ────────────────────────────────────────────

    def test_coding_agent_prohibits_git_commit_via_bash(self, coding_agent_text):
        """The prompt must contain a clear, explicit prohibition on
        running `git commit` via the Bash tool. The exact wording can
        change, but the intent must be unambiguous."""
        # Look for the magic phrases from the current version
        assert "git commit" in coding_agent_text
        assert "git push" in coding_agent_text
        # Some form of "never" / "do not" / "blocked" must be near the warning
        lower = coding_agent_text.lower()
        assert any(
            word in lower for word in ("never", "do not", "blocked", "must not")
        ), (
            "Coding agent prompt mentions git commit/push but does not "
            "explicitly forbid them. The prompt must contain a clear "
            "prohibition (never/do not/blocked) so the agent doesn't try."
        )

    def test_coding_agent_mentions_git_commit_mcp_tool(self, coding_agent_text):
        """It's not enough to forbid the wrong path — the prompt must
        also point at the right one. Otherwise the agent gets blocked
        and has no idea what to do instead."""
        assert "git_commit" in coding_agent_text, (
            "Coding agent prompt must reference the `git_commit` MCP tool "
            "as the alternative to local `git commit`."
        )

    def test_coding_agent_mentions_git_create_pr_mcp_tool(self, coding_agent_text):
        assert "git_create_pr" in coding_agent_text, (
            "Coding agent prompt must reference the `git_create_pr` MCP tool."
        )

    def test_coding_agent_mentions_git_merge_mcp_tool(self, coding_agent_text):
        """`git_merge` is the rebase replacement; the prompt must steer
        the agent there instead of letting it try `git rebase`."""
        assert "git_merge" in coding_agent_text, (
            "Coding agent prompt must reference the `git_merge` MCP tool "
            "as the replacement for `git rebase`."
        )

    def test_coding_agent_warns_against_rebase(self, coding_agent_text):
        """Even though rebase isn't blocked by the hook (it's
        structurally neutralized), the prompt must discourage it so
        the agent doesn't waste a session trying to use it."""
        assert "git rebase" in coding_agent_text
        # The warning must appear in a "do not" context, not just an
        # innocent mention
        rebase_idx = coding_agent_text.find("git rebase")
        # Look at the 200 chars before the mention for the warning
        context_before = coding_agent_text[max(0, rebase_idx - 200) : rebase_idx]
        context_after = coding_agent_text[rebase_idx : rebase_idx + 200]
        full_context = (context_before + context_after).lower()
        assert any(
            word in full_context
            for word in ("do not", "never", "avoid", "discourage")
        ), (
            "Coding agent prompt mentions `git rebase` but the surrounding "
            "context does not warn against it. Add a clear discouragement."
        )

    def test_coding_agent_explains_conflict_resolution_path(self, coding_agent_text):
        """When `git_merge` fails with a conflict, the agent needs to
        know exactly how to resolve it manually. The prompt must
        document the four-step resolution flow that matches what
        merge_via_api's error message says."""
        assert "merge conflict" in coding_agent_text.lower() or "conflict" in coding_agent_text.lower()
        # The four steps reference these specific commands/tools
        assert "git fetch origin" in coding_agent_text
        assert "git_commit" in coding_agent_text
        assert "Edit" in coding_agent_text  # tool name for resolving conflicts

    # ── bug_fix_tdd.txt ─────────────────────────────────────────────

    def test_bug_fix_tdd_prohibits_git_commit_via_bash(self, bug_fix_tdd_text):
        """The bug-fix workflow has its own Phase 5 (Ship) section
        that needs the same prohibition, since this prompt may be
        loaded without coding_agent.txt as the parent."""
        assert "git_commit" in bug_fix_tdd_text, (
            "Bug-fix TDD prompt must reference the `git_commit` MCP tool."
        )
        # Must contain some form of "do not run git commit via Bash"
        lower = bug_fix_tdd_text.lower()
        assert "never" in lower or "blocked" in lower or "do not" in lower, (
            "Bug-fix TDD prompt mentions git commit but lacks an explicit "
            "prohibition on running it via Bash."
        )
