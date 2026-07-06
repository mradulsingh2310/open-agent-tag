"""Unified diff parser — converts GitHub patch strings into structured hunks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

HUNK_HEADER_RE = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)?$"
)

EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".jsx": "jsx",
    ".java": "java",
    ".kt": "kotlin",
    ".go": "go",
    ".rs": "rust",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cs": "csharp",
    ".swift": "swift",
    ".scala": "scala",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "bash",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".less": "less",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".xml": "xml",
    ".sql": "sql",
    ".md": "markdown",
    ".mdx": "mdx",
    ".graphql": "graphql",
    ".gql": "graphql",
    ".proto": "protobuf",
    ".dockerfile": "dockerfile",
    ".tf": "hcl",
    ".vim": "vim",
    ".lua": "lua",
    ".r": "r",
    ".R": "r",
    ".dart": "dart",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".hs": "haskell",
    ".pl": "perl",
    ".m": "objectivec",
    ".vue": "vue",
    ".svelte": "svelte",
}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg",
    ".pdf", ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".mp3", ".mp4", ".wav", ".avi", ".mov",
    ".exe", ".dll", ".so", ".dylib",
    ".class", ".pyc", ".pyo",
    ".lock",
}


@dataclass
class HunkLine:
    type: str  # "add" | "remove" | "context"
    content: str
    old_line: int | None = None
    new_line: int | None = None


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    header: str
    lines: list[HunkLine] = field(default_factory=list)


def parse_unified_diff(patch: str | None) -> list[Hunk]:
    """Parse a GitHub unified diff patch into structured hunks with line numbers."""
    if not patch:
        return []

    hunks: list[Hunk] = []
    current_hunk: Hunk | None = None
    old_line = 0
    new_line = 0

    for raw_line in patch.split("\n"):
        m = HUNK_HEADER_RE.match(raw_line)
        if m:
            current_hunk = Hunk(
                old_start=int(m.group(1)),
                old_count=int(m.group(2)) if m.group(2) else 1,
                new_start=int(m.group(3)),
                new_count=int(m.group(4)) if m.group(4) else 1,
                header=raw_line,
            )
            hunks.append(current_hunk)
            old_line = current_hunk.old_start
            new_line = current_hunk.new_start
            continue

        if current_hunk is None:
            continue

        if raw_line.startswith("+"):
            current_hunk.lines.append(
                HunkLine(type="add", content=raw_line[1:], old_line=None, new_line=new_line)
            )
            new_line += 1
        elif raw_line.startswith("-"):
            current_hunk.lines.append(
                HunkLine(type="remove", content=raw_line[1:], old_line=old_line, new_line=None)
            )
            old_line += 1
        elif raw_line.startswith("\\"):
            # "\ No newline at end of file" — skip
            continue
        else:
            # Context line (starts with space or is empty)
            content = raw_line[1:] if raw_line.startswith(" ") else raw_line
            current_hunk.lines.append(
                HunkLine(type="context", content=content, old_line=old_line, new_line=new_line)
            )
            old_line += 1
            new_line += 1

    return hunks


def infer_language(filename: str) -> str | None:
    """Infer programming language from file extension."""
    # Check for special filenames first
    basename = filename.rsplit("/", 1)[-1].lower()
    if basename == "dockerfile":
        return "dockerfile"
    if basename == "makefile":
        return "makefile"
    if basename in (".gitignore", ".dockerignore", ".env"):
        return "bash"

    # Check by extension
    dot_idx = filename.rfind(".")
    if dot_idx == -1:
        return None
    ext = filename[dot_idx:].lower()
    return EXTENSION_LANGUAGE_MAP.get(ext)


def is_binary(filename: str) -> bool:
    """Check if a file is likely binary based on its extension."""
    dot_idx = filename.rfind(".")
    if dot_idx == -1:
        return False
    ext = filename[dot_idx:].lower()
    return ext in BINARY_EXTENSIONS


def hunk_to_dict(hunk: Hunk) -> dict:
    """Serialize a Hunk to a JSON-friendly dict."""
    return {
        "old_start": hunk.old_start,
        "old_count": hunk.old_count,
        "new_start": hunk.new_start,
        "new_count": hunk.new_count,
        "header": hunk.header,
        "lines": [
            {
                "type": line.type,
                "content": line.content,
                "old_line": line.old_line,
                "new_line": line.new_line,
            }
            for line in hunk.lines
        ],
    }
