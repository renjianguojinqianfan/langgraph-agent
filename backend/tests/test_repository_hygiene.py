"""Repository hygiene guards (G7/G10): secrets stay untracked and local state ignored.

Git itself is the seam: ``ls-files`` states what is actually in the index and
``check-ignore --no-index`` states what a future ``git add`` would refuse. The
tests deliberately ask about paths that do not exist yet so deleting a rule
turns them red before a real secret is ever staged.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is required")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def _tracked_paths() -> list[str]:
    result = _git("ls-files", "-z")
    assert result.returncode == 0, result.stderr
    return [path for path in result.stdout.split("\0") if path]


def _is_ignored(path: str) -> bool:
    result = _git("check-ignore", "--no-index", "-q", "--", path)
    assert result.returncode in (0, 1), result.stderr
    return result.returncode == 0


def test_local_secret_files_are_not_tracked() -> None:
    tracked = _tracked_paths()
    assert ".env.example" in tracked
    forbidden = []
    for path in tracked:
        name = PurePosixPath(path).name
        if name == ".env.example":
            continue
        if name == "credentials.json" or (name == ".env" or name.startswith(".env.") or name.endswith(".env")):
            forbidden.append(path)
    assert not forbidden, f"local secrets are tracked: {forbidden}"


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        "data/tasks.json",
        "frontend/dist/index.html",
    ],
)
def test_local_state_is_ignored(path: str) -> None:
    assert _is_ignored(path), f"{path} is not covered by .gitignore"


def test_env_example_is_the_documented_exception() -> None:
    assert not _is_ignored(".env.example")
