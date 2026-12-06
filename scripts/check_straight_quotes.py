#!/usr/bin/env python3
"""检查 tracked Markdown 文件无弯引号（unslop 规则 19）。

口径：
- 检查 git ls-files 列出的所有 .md 文件
- 排除 docs/archive/（历史封存）和 docs/assets/verification/（历史快照）
- 排除 .agents/skills/（上游 vendoring，不做本地修订）
- 排除代码块（```...```）和行内代码（`...`）内的弯引号
"""

import re
import subprocess
import sys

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

def main() -> int:
    result = subprocess.run(
        ["git", "ls-files", "*.md"],
        capture_output=True, text=True, check=True,
    )
    files = [f for f in result.stdout.splitlines() if not is_excluded(f)]

    bad = []
    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except Exception:
            continue
        stripped = strip_code_regions(text)
        count = sum(stripped.count(c) for c in CURLY)
        if count:
            bad.append((path, count))

    if bad:
        for path, count in bad:
            print(f"FAIL {path}: {count} curly quotes", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
