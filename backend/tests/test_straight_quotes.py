"""Regression tests for ``scripts/check_straight_quotes.py``.

The old script resolved ``git ls-files`` and every file path against the
caller's cwd. Run from ``scripts/`` it saw no Markdown files, swallowed the
missing-file error, and exited 0 with nothing scanned. It also treated every
read failure as "nothing to report". These checks run a copied script inside
throwaway Git repositories, so both the cwd bug and fail-open reads are pinned
on every platform.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from backend.tests.conftest import load_pre_commit_hook

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check_straight_quotes.py"


def _init_repo(tmp_path: Path, readme: str) -> Path:
    script = tmp_path / "scripts" / SCRIPT.name
    script.parent.mkdir(parents=True)
    shutil.copy2(SCRIPT, script)
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    return script


def _run(script: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script)],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("cwd_kind", ["repo-root", "scripts-dir"])
def test_curly_quotes_fail_independently_of_cwd(tmp_path: Path, cwd_kind: str) -> None:
    script = _init_repo(tmp_path, 'A prose "quote" is straight; “this one” is not.\n')
    cwd = tmp_path if cwd_kind == "repo-root" else script.parent

    result = _run(script, cwd)

    assert result.returncode == 1, f"curly quote went unseen from {cwd_kind}"
    assert "README.md" in result.stdout + result.stderr


@pytest.mark.parametrize("cwd_kind", ["repo-root", "scripts-dir"])
def test_code_regions_are_examples_not_violations(tmp_path: Path, cwd_kind: str) -> None:
    readme = (
        "```markdown\n“inside a fence”\n```\n\n"
        "Inline `“inside code”` is documentation.\n"
        "Straight quotes outside are fine: \"like this\".\n"
    )
    script = _init_repo(tmp_path, readme)
    cwd = tmp_path if cwd_kind == "repo-root" else script.parent

    assert _run(script, cwd).returncode == 0


def test_unreadable_tracked_markdown_fails_closed(tmp_path: Path) -> None:
    script = _init_repo(tmp_path, "clean\n")
    (tmp_path / "README.md").unlink()

    result = _run(script, script.parent)

    assert result.returncode == 1, "a tracked file that cannot be read must not pass"
    assert "README.md" in result.stdout + result.stderr


def test_pre_commit_hook_covers_every_tracked_markdown_surface() -> None:
    hook = load_pre_commit_hook("straight-quotes")
    assert hook is not None, "Register check_straight_quotes.py as a pre-commit hook"
    assert hook["entry"] == ".venv314/Scripts/python.exe scripts/check_straight_quotes.py"
    assert hook["language"] == "system"
    assert hook["pass_filenames"] is False
    pattern = re.compile(hook["files"])
    covered = [
        "README.md",
        "docs/new.md",
        ".agents/retros/new.md",
        ".agents/skills/new/SKILL.md",
        "lessons/new.md",
        "learning-records/new.md",
        "scripts/check_straight_quotes.py",
        "backend/tests/test_straight_quotes.py",
    ]
    missing = [path for path in covered if pattern.search(path) is None]
    assert not missing, f"straight-quotes hook misses tracked Markdown locations: {missing}"
    assert pattern.search("backend/core/agent/nodes.py") is None
