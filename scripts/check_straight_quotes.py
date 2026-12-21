#!/usr/bin/env python3
"""检查 tracked Markdown 文件无弯引号（unslop 规则 19）。

口径：
- 检查 git ls-files 列出的所有 .md 文件
- 排除 docs/archive/（历史封存）和 docs/assets/verification/（历史快照）
- 排除 .agents/skills/（上游 vendoring，不做本地修订）
- 排除代码块（```...```）和行内代码（`...`）内的弯引号
- Git 与文件读取都锚定到脚本所在仓库，从任意 cwd 启动结果一致
- tracked 文件无法读取时失败，不当作“没有发现问题”
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CURLY = "\u201c\u201d\u2018\u2019"

EXCLUDE_PREFIXES = (
    "docs/archive/",
    "docs/assets/verification/",
    ".agents/skills/",
)

def is_excluded(path: str) -> bool:
    return any(path.startswith(p) for p in EXCLUDE_PREFIXES)

def strip_code_regions(text: str) -> str:
    # Remove fenced code blocks
    text = re.sub(r"```[\s\S]*?```", "", text)
    # Remove inline code spans
    text = re.sub(r"`[^`]*`", "", text)
    return text

def check() -> tuple[list[tuple[str, int]], list[str]]:
    result = subprocess.run(
        ["git", "ls-files", "*.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    files = [f for f in result.stdout.splitlines() if not is_excluded(f)]

    bad: list[tuple[str, int]] = []
    unreadable: list[str] = []
    for path in files:
        try:
            text = (ROOT / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            unreadable.append(f"{path} ({type(exc).__name__})")
            continue
        stripped = strip_code_regions(text)
        count = sum(stripped.count(c) for c in CURLY)
        if count:
            bad.append((path, count))
    return bad, unreadable

def main() -> int:
    bad, unreadable = check()

    if unreadable:
        for path in unreadable:
            print(f"FAIL {path}: tracked Markdown cannot be read", file=sys.stderr)
    if bad:
        for path, count in bad:
            print(f"FAIL {path}: {count} curly quotes", file=sys.stderr)
    return 1 if bad or unreadable else 0

if __name__ == "__main__":
    sys.exit(main())
