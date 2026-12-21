"""Fail when a tracked Markdown file links to a missing relative target.

Usage: python scripts/check_doc_links.py
External URLs, bare anchors and absolute paths are out of scope. Fenced and
inline code are examples, not links. Every path component must match the
on-disk spelling exactly, so a case-only mismatch fails on Windows as well as
Linux.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")
FENCE_OPEN = re.compile(r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$")


def tracked_markdown() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return [ROOT / line for line in out.stdout.splitlines() if line]


def _opening_fence(line: str) -> tuple[str, int] | None:
    match = FENCE_OPEN.fullmatch(line)
    if match is None:
        return None
    fence = match.group("fence")
    if fence[0] == "`" and "`" in match.group("info"):
        return None  # backtick fences cannot carry backticks in their info string
    return fence[0], len(fence)


def _is_closing_fence(line: str, marker: str, minimum: int) -> bool:
    stripped = line.lstrip(" \t")
    if len(line) - len(stripped) > 3:
        return False
    run = len(stripped) - len(stripped.lstrip(marker))
    return run >= minimum and not stripped[run:].strip(" \t")


def _inline_code_end(line: str, start: int, run: int) -> int | None:
    position = start + run
    while position < len(line):
        if line[position] != "`":
            position += 1
            continue
        end = position
        while end < len(line) and line[end] == "`":
            end += 1
        if end - position == run:
            return end
        position = end
    return None


def _strip_inline_code(line: str) -> str:
    """Drop same-line code spans; leave unmatched delimiters as visible text."""
    parts: list[str] = []
    position = 0
    while position < len(line):
        if line[position] != "`":
            parts.append(line[position])
            position += 1
            continue
        end = position
        while end < len(line) and line[end] == "`":
            end += 1
        close = _inline_code_end(line, position, end - position)
        if close is None:
            parts.append(line[position:end])
            position = end
        else:
            position = close
    return "".join(parts)


def strip_code_regions(text: str) -> str:
    """Remove fenced blocks and same-line code spans so examples are not links."""
    parts: list[str] = []
    fence: tuple[str, int] | None = None
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        ending = line[len(content) :]
        if fence is not None:
            if _is_closing_fence(content, *fence):
                fence = None
            parts.append(ending)
            continue
        opening = _opening_fence(content)
        if opening is not None:
            fence = opening
            parts.append(ending)
            continue
        parts.append(_strip_inline_code(content) + ending)
    return "".join(parts)


def _exists_with_exact_case(parent: Path, target: str) -> bool:
    """Resolve a relative link while requiring exact spelling at every segment.

    ``Path.exists()`` is case-insensitive on Windows and case-sensitive on Linux.
    Walking directory entries with exact string comparison gives one verdict on
    both platforms, including mismatches in intermediate directory names.
    """
    current = parent
    for part in target.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            current = current.parent
            continue
        try:
            names = {entry.name for entry in current.iterdir()}
        except OSError:
            return False
        if part not in names:
            return False
        current = current / part
    return current.exists()


def check() -> list[str]:
    broken: list[str] = []
    for path in tracked_markdown():
        if not path.is_file():
            continue
        text = strip_code_regions(path.read_text(encoding="utf-8"))
        for match in LINK.finditer(text):
            target = match.group(1).strip("<>")
            if re.match(r"^(?:https?:|mailto:|#|/)", target):
                continue
            clean = unquote(target.split("#", 1)[0].split("?", 1)[0])
            if not clean:
                continue
            if not _exists_with_exact_case(path.parent, clean):
                broken.append(f"{path.relative_to(ROOT)} -> {target}")
    return broken


def main() -> int:
    broken = check()
    if broken:
        print("Broken relative links:")
        for item in broken:
            print(f"  {item}")
        return 1
    print("All tracked Markdown relative links resolve.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
