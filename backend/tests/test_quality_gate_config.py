"""Mechanical guards for the quality-gate configuration (G4).

``pyproject.toml`` is the single source for the ruff/mypy gate, CI runs the
documented commands verbatim, and pre-commit's mypy hook must see the same file
set as CI. The gate also has a zero-debt contract: no mypy overrides, no ruff
per-file ignores and no ``# type: ignore`` directives. Dev-tool pinning is
checked at the syntax level so a range cannot quietly replace an exact pin.
"""

from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path
from typing import Any

import yaml

from backend.tests.conftest import load_pre_commit_hook

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = REPO_ROOT / "pyproject.toml"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
REQUIREMENTS_DEV = REPO_ROOT / "requirements-dev.txt"

_TYPE_IGNORE = re.compile(r"#\s*type:\s*ignore(?:\[|\s|$)")
_EXACT_PIN = re.compile(r"^([A-Za-z0-9_.-]+)==([^=<>!~\s]+)$")


def _toml() -> dict[str, Any]:
    import tomllib

    with PYPROJECT.open("rb") as handle:
        return tomllib.load(handle)


def _backend_test_commands() -> list[str]:
    ci = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    return [
        step["run"]
        for step in ci["jobs"]["backend-test"]["steps"]
        if isinstance(step, dict) and isinstance(step.get("run"), str)
    ]


def _type_ignore_comments(source: str) -> list[str]:
    """Return ``# type: ignore`` comment tokens (strings are not comments)."""
    found: list[str] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT and _TYPE_IGNORE.match(token.string):
            found.append(token.string)
    return found


def _python_sources() -> list[Path]:
    paths = [*sorted((REPO_ROOT / "backend").rglob("*.py")), *sorted((REPO_ROOT / "scripts").rglob("*.py"))]
    paths.append(REPO_ROOT / "start.py")
    return paths


def test_ci_runs_the_documented_ruff_and_mypy_commands() -> None:
    commands = _backend_test_commands()
    assert "python -m ruff check backend scripts start.py" in commands
    assert "python -m mypy" in commands


def test_mypy_has_no_overrides_and_covers_backend_and_start_py() -> None:
    mypy = _toml()["tool"]["mypy"]
    assert "overrides" not in mypy, "mypy overrides are a zero-debt violation"
    assert mypy["files"] == ["backend", "start.py"]


def test_ruff_has_no_per_file_ignores() -> None:
    lint = _toml()["tool"]["ruff"]["lint"]
    assert "per-file-ignores" not in lint
    assert "extend-per-file-ignores" not in lint


def test_type_ignore_detector_sees_directives_but_not_strings() -> None:
    source = (
        "x = 1  # type: ignore[assignment]\n"
        "y = 'a literal # type: ignore in a string'\n"
        "z = 2  # ordinary comment\n"
    )
    assert _type_ignore_comments(source) == ["# type: ignore[assignment]"]


def test_repo_has_no_type_ignore_directives() -> None:
    sources = _python_sources()
    assert sources, "the type-ignore scan found no Python sources"
    violations = {
        path.relative_to(REPO_ROOT).as_posix(): lines
        for path in sources
        if (lines := _type_ignore_comments(path.read_text(encoding="utf-8")))
    }
    assert not violations, f"type: ignore directives are forbidden: {violations}"


def test_pre_commit_mypy_hook_matches_backend_and_start_py() -> None:
    hook = load_pre_commit_hook("mypy")
    assert hook is not None, "pre-commit is missing the mypy hook"
    pattern = re.compile(hook["files"])
    assert pattern.search("backend/config.py")
    assert pattern.search("start.py"), "mypy hook skips start.py even though mypy checks it"


def test_dev_tools_are_exactly_pinned() -> None:
    pins: dict[str, str] = {}
    for raw in REQUIREMENTS_DEV.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = _EXACT_PIN.fullmatch(line)
        assert match is not None, f"dev tool is not exactly pinned: {line!r}"
        pins[match.group(1)] = match.group(2)
    assert {"ruff", "mypy", "pre-commit"} <= set(pins)
