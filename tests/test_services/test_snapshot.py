"""Tests for SnapshotService — shadow git repo for file state tracking.

These tests create a real temporary git-like worktree and verify that
the SnapshotService correctly tracks, diffs, and restores file state
using its shadow git repo.
"""

from __future__ import annotations

import os
import shutil
import tempfile

import pytest

from open_agent_tag.services.snapshot import Patch, SnapshotService

pytestmark = pytest.mark.asyncio


@pytest.fixture
def worktree(tmp_path):
    """Create a temporary worktree directory with some initial files."""
    wt = tmp_path / "worktree"
    wt.mkdir()
    # Create some files
    (wt / "hello.py").write_text("print('hello')\n")
    (wt / "README.md").write_text("# Hello\n")
    (wt / "subdir").mkdir()
    (wt / "subdir" / "module.py").write_text("x = 1\n")
    return str(wt)


@pytest.fixture
def snapshot_svc(worktree):
    """Create a SnapshotService for the test worktree."""
    svc = SnapshotService(worktree)
    yield svc
    # Cleanup shadow git dir
    if os.path.exists(svc.gitdir):
        shutil.rmtree(svc.gitdir, ignore_errors=True)


class TestSnapshotTrack:
    """Test track() — capturing working tree state."""

    async def test_track_returns_hash(self, snapshot_svc):
        tree_hash = await snapshot_svc.track()
        assert tree_hash is not None
        assert len(tree_hash) == 40  # SHA-1 hex

    async def test_track_same_state_returns_same_hash(self, snapshot_svc):
        h1 = await snapshot_svc.track()
        h2 = await snapshot_svc.track()
        assert h1 == h2

    async def test_track_different_state_returns_different_hash(self, snapshot_svc, worktree):
        h1 = await snapshot_svc.track()

        # Modify a file
        with open(os.path.join(worktree, "hello.py"), "w") as f:
            f.write("print('world')\n")

        h2 = await snapshot_svc.track()
        assert h1 != h2


class TestSnapshotPatch:
    """Test patch() — detecting changed files."""

    async def test_no_changes(self, snapshot_svc):
        h = await snapshot_svc.track()
        patch = await snapshot_svc.patch(h)
        assert patch.hash == h
        assert patch.files == []

    async def test_modified_file(self, snapshot_svc, worktree):
        h = await snapshot_svc.track()

        with open(os.path.join(worktree, "hello.py"), "w") as f:
            f.write("print('modified')\n")

        patch = await snapshot_svc.patch(h)
        assert len(patch.files) == 1
        assert patch.files[0].endswith("hello.py")

    async def test_new_file(self, snapshot_svc, worktree):
        h = await snapshot_svc.track()

        with open(os.path.join(worktree, "new_file.ts"), "w") as f:
            f.write("const x = 1;\n")

        patch = await snapshot_svc.patch(h)
        assert len(patch.files) == 1
        assert patch.files[0].endswith("new_file.ts")

    async def test_deleted_file(self, snapshot_svc, worktree):
        h = await snapshot_svc.track()
        os.unlink(os.path.join(worktree, "README.md"))

        patch = await snapshot_svc.patch(h)
        assert len(patch.files) == 1
        assert patch.files[0].endswith("README.md")

    async def test_multiple_changes(self, snapshot_svc, worktree):
        h = await snapshot_svc.track()

        with open(os.path.join(worktree, "hello.py"), "w") as f:
            f.write("print('changed')\n")
        with open(os.path.join(worktree, "new.py"), "w") as f:
            f.write("y = 2\n")
        os.unlink(os.path.join(worktree, "README.md"))

        patch = await snapshot_svc.patch(h)
        assert len(patch.files) == 3


class TestSnapshotDiffFull:
    """Test diff_full() — per-file diff information."""

    async def test_diff_full_modified(self, snapshot_svc, worktree):
        h1 = await snapshot_svc.track()

        with open(os.path.join(worktree, "hello.py"), "w") as f:
            f.write("print('world')\nprint('hello')\n")

        h2 = await snapshot_svc.track()
        diffs = await snapshot_svc.diff_full(h1, h2)
        assert len(diffs) == 1
        assert diffs[0].status == "modified"
        assert diffs[0].language == "python"
        assert diffs[0].additions > 0

    async def test_diff_full_added(self, snapshot_svc, worktree):
        h1 = await snapshot_svc.track()

        with open(os.path.join(worktree, "app.ts"), "w") as f:
            f.write("const app = 'hello';\n")

        h2 = await snapshot_svc.track()
        diffs = await snapshot_svc.diff_full(h1, h2)
        assert len(diffs) == 1
        assert diffs[0].status == "added"
        assert diffs[0].language == "typescript"

    async def test_diff_full_no_changes(self, snapshot_svc):
        h1 = await snapshot_svc.track()
        diffs = await snapshot_svc.diff_full(h1, h1)
        assert diffs == []


class TestSnapshotRestore:
    """Test restore() — restoring working tree to a snapshot."""

    async def test_restore_reverts_modification(self, snapshot_svc, worktree):
        original_content = "print('hello')\n"
        h = await snapshot_svc.track()

        # Modify file
        hello_path = os.path.join(worktree, "hello.py")
        with open(hello_path, "w") as f:
            f.write("print('modified')\n")

        assert await snapshot_svc.restore(h)
        with open(hello_path) as f:
            assert f.read() == original_content


class TestSnapshotRevertFiles:
    """Test revert_files() — per-file granular revert."""

    async def test_revert_modified_file(self, snapshot_svc, worktree):
        h = await snapshot_svc.track()

        hello_path = os.path.join(worktree, "hello.py")
        with open(hello_path, "w") as f:
            f.write("print('changed')\n")

        patch = await snapshot_svc.patch(h)
        count = await snapshot_svc.revert_files([patch])
        assert count == 1
        with open(hello_path) as f:
            assert f.read() == "print('hello')\n"

    async def test_revert_deletes_new_file(self, snapshot_svc, worktree):
        h = await snapshot_svc.track()

        new_file = os.path.join(worktree, "brand_new.py")
        with open(new_file, "w") as f:
            f.write("new stuff\n")

        patch = await snapshot_svc.patch(h)
        count = await snapshot_svc.revert_files([patch])
        assert count == 1
        assert not os.path.exists(new_file)


class TestSnapshotCleanup:
    """Test cleanup() — garbage collection."""

    async def test_cleanup_runs_without_error(self, snapshot_svc):
        await snapshot_svc.track()
        await snapshot_svc.cleanup()
