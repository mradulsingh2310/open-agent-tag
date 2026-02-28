#!/usr/bin/env python3
"""Move mid-file module-level imports to the top of the file.

Parses Python files using `ast`, identifies import statements that appear
after non-import code, and moves them to the top (after any docstring,
__future__ imports, and comments).

Usage:
    python scripts/fix_imports.py [paths...]        # dry-run (default)
    python scripts/fix_imports.py --fix [paths...]   # apply changes

If no paths are given, defaults to strike/ and tests/.
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path


def _is_import(node: ast.stmt) -> bool:
    return isinstance(node, (ast.Import, ast.ImportFrom))


def _is_future_import(node: ast.stmt) -> bool:
    return isinstance(node, ast.ImportFrom) and node.module == "__future__"


def _is_docstring(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, (ast.Constant, ast.Str))
    )


def _get_source_segment(lines: list[str], node: ast.stmt) -> list[str]:
    """Extract source lines for an AST node (1-indexed to 0-indexed)."""
    start = node.lineno - 1
    end = node.end_lineno  # end_lineno is 1-indexed, exclusive after slice
    return lines[start:end]


def fix_file(path: Path, *, apply: bool = False) -> bool:
    """Fix imports in a single file. Returns True if changes needed/made."""
    source = path.read_text()
    lines = source.splitlines(keepends=True)

    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return False

    if not tree.body:
        return False

    # Phase 1: classify top-level statements
    # Find the "header" region: docstring + __future__ + initial contiguous imports
    header_end = 0  # index in tree.body where header ends
    seen_non_import = False
    misplaced: list[ast.stmt] = []

    for i, node in enumerate(tree.body):
        if _is_docstring(node) and i == 0:
            header_end = i + 1
            continue
        if _is_future_import(node):
            header_end = i + 1
            continue
        if _is_import(node) and not seen_non_import:
            header_end = i + 1
            continue
        if _is_import(node) and seen_non_import:
            misplaced.append(node)
            continue
        seen_non_import = True

    if not misplaced:
        return False

    # Phase 2: rebuild the file
    # Collect line ranges to remove (0-indexed, inclusive)
    remove_ranges: list[tuple[int, int]] = []
    import_lines: list[str] = []

    for node in misplaced:
        start = node.lineno - 1
        end = node.end_lineno - 1
        import_lines.extend(lines[start : end + 1])
        remove_ranges.append((start, end))

        # Also remove a blank line immediately before if it was separating from code
        # (we'll let the insertion handle spacing)

    # Find insertion point: right after the last header import
    if header_end > 0:
        last_header_node = tree.body[header_end - 1]
        insert_at = last_header_node.end_lineno  # 1-indexed, so this is the line after
    else:
        insert_at = 0

    # Build new lines
    new_lines: list[str] = []
    removed = set()
    for start, end in remove_ranges:
        for ln in range(start, end + 1):
            removed.add(ln)

    for i, line in enumerate(lines):
        if i == insert_at:
            new_lines.extend(import_lines)
        if i not in removed:
            new_lines.append(line)

    # Edge case: insert_at is past the end
    if insert_at >= len(lines):
        new_lines.extend(import_lines)

    new_source = "".join(new_lines)

    if new_source == source:
        return False

    if apply:
        path.write_text(new_source)
        print(f"  FIXED: {path} ({len(misplaced)} import(s) moved)")
    else:
        print(f"  WOULD FIX: {path} ({len(misplaced)} import(s) to move)")
        for node in misplaced:
            segment = "".join(_get_source_segment(lines, node)).strip()
            print(f"    L{node.lineno}: {segment}")

    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", default=["strike", "tests"])
    parser.add_argument("--fix", action="store_true", help="Apply changes (default: dry-run)")
    args = parser.parse_args()

    targets: list[Path] = []
    for p in args.paths:
        path = Path(p)
        if path.is_file():
            targets.append(path)
        elif path.is_dir():
            targets.extend(sorted(path.rglob("*.py")))
        else:
            print(f"Warning: {p} not found, skipping", file=sys.stderr)

    changed = 0
    for target in targets:
        if fix_file(target, apply=args.fix):
            changed += 1

    mode = "Fixed" if args.fix else "Would fix"
    print(f"\n{mode} {changed} file(s).")
    if not args.fix and changed:
        print("Run with --fix to apply changes.")


if __name__ == "__main__":
    main()
