"""Mechanical guards for the quality-gate configuration.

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

from backend.config import Settings
from backend.tests.conftest import load_pre_commit_hook

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = REPO_ROOT / "pyproject.toml"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
REQUIREMENTS_DEV = REPO_ROOT / "requirements-dev.txt"
ENV_EXAMPLE = REPO_ROOT / ".env.example"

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


def _env_keys_not_in_settings(keys, fields) -> list[str]:
    field_names = {name.lower() for name in fields}
    return sorted(key for key in keys if key.lower() not in field_names)


def _env_example_keys() -> dict[str, str]:
    entries: dict[str, str] = {}
    for raw in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, separator, value = line.partition("=")
        assert separator and key.strip(), f"invalid .env.example entry: {raw!r}"
        entries[key.strip()] = value.strip()
    return entries


def test_env_example_keys_map_to_case_insensitive_settings_fields() -> None:
    entries = _env_example_keys()
    assert entries
    assert _env_keys_not_in_settings(entries, Settings.model_fields) == []


def test_env_example_simple_booleans_parse_as_settings_fields() -> None:
    entries = _env_example_keys()
    for name, field in Settings.model_fields.items():
        if field.annotation is not bool or name not in entries:
            continue
        raw = entries[name]
        assert raw.lower() in {"true", "false"}, f"{name} is not a simple boolean"
        settings = Settings.model_validate({name: raw})
        assert getattr(settings, name) is (raw.lower() == "true")


def test_env_key_guard_rejects_an_unknown_key() -> None:
    assert _env_keys_not_in_settings(["definitely_missing_key"], Settings.model_fields) == [
        "definitely_missing_key"
    ]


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


def _minor(version: str) -> str:
    text = version.strip()
    if re.fullmatch(r"py\d+", text):
        text = text[2:]
        return f"{text[0]}.{text[1:]}"
    match = re.match(r"^(\d+)\.(\d+)", text)
    assert match is not None, f"无法解析 Python 版本：{version!r}"
    return f"{match.group(1)}.{match.group(2)}"


def test_python_version_is_consistent_across_all_gate_surfaces() -> None:
    project = _toml()
    requires_python = project["project"]["requires-python"]
    assert requires_python.replace(" ", "") == ">=3.14,<3.15", (
        f"pyproject.toml requires-python 须钉在 >=3.14,<3.15，抬上界需人工评估，实测 {requires_python!r}"
    )
    ci = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    docs_ci = yaml.safe_load(
        (REPO_ROOT / ".github/workflows/docs.yml").read_text(encoding="utf-8")
    )
    versions = {
        ".python-version": (REPO_ROOT / ".python-version").read_text(encoding="utf-8"),
        "pyproject.toml requires-python": "3.14",
        "pyproject.toml ruff target-version": project["tool"]["ruff"]["target-version"],
        "pyproject.toml mypy python_version": project["tool"]["mypy"]["python_version"],
    }
    setup_jobs = [
        ("ci.yml", job, ci["jobs"][job]["steps"])
        for job in ("backend-test", "backend-windows-smoke")
    ]
    for job, job_def in docs_ci["jobs"].items():
        setup_jobs.append(("docs.yml", job, job_def["steps"]))
    for workflow, job, steps in setup_jobs:
        setup = next(
            step for step in steps
            if isinstance(step, dict) and step.get("uses", "").startswith("actions/setup-python@")
        )
        versions[f"{workflow} {job} setup-python"] = setup["with"]["python-version"]
    resolved = {source: _minor(version) for source, version in versions.items()}
    assert set(resolved.values()) == {"3.14"}, f"Python 次版本必须统一为 3.14：{resolved}"


def test_packaging_has_one_build_requirement_and_requirements_dependency_source() -> None:
    project = _toml()
    assert project["build-system"]["build-backend"] == "setuptools.build_meta"
    requires = project["build-system"]["requires"]
    assert len(requires) == 1 and re.fullmatch(r"setuptools(?:[<>=!~].*)?", requires[0]), (
        f"pyproject.toml [build-system].requires 应只保留 setuptools 一项，实测 {requires}"
    )
    assert "dependencies" in project["project"]["dynamic"], (
        "pyproject.toml project.dynamic 必须包含 dependencies，运行期依赖只从 requirements.txt 读"
    )
    assert project["tool"]["setuptools"]["dynamic"]["dependencies"]["file"] == ["requirements.txt"]
    assert project["project"]["scripts"]["qianfan"] == "backend.cli:main"


def test_pre_commit_python_hooks_use_the_relative_environment_without_pins() -> None:
    config = yaml.safe_load((REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = [hook for repo in config["repos"] for hook in repo["hooks"]]
    by_id = {hook["id"]: hook for hook in hooks}
    python_hooks = [hook for hook in hooks if ".venv314/Scripts/python.exe" in hook["entry"]]
    for core_id in ("ruff", "mypy"):
        assert core_id in by_id, f".pre-commit-config.yaml 缺核心钩子 {core_id!r}"
        if by_id[core_id] not in python_hooks:
            python_hooks.append(by_id[core_id])
    for hook in python_hooks:
        entry = hook["entry"]
        assert hook["language"] == "system", (
            f".pre-commit-config.yaml 钩子 {hook['id']} 必须用 language: system"
        )
        assert entry.startswith(".venv314/Scripts/python.exe"), (
            f".pre-commit-config.yaml 钩子 {hook['id']} entry 必须以 .venv314/Scripts/python.exe 开头"
        )
        assert "==" not in entry, (
            f".pre-commit-config.yaml 钩子 {hook['id']} 不得在解释器路径写版本号；版本只钉在 requirements-dev.txt"
        )
    assert "commit-msg" in config["default_install_hook_types"], (
        ".pre-commit-config.yaml default_install_hook_types 必须包含 commit-msg"
    )
    commit_msg_hook = by_id.get("commit-msg-format")
    assert commit_msg_hook is not None, ".pre-commit-config.yaml 缺 commit-msg-format 钩子"
    assert "scripts/validate_commit_msg.py" in commit_msg_hook["entry"], (
        "commit-msg-format 必须调用 scripts/validate_commit_msg.py"
    )
    assert commit_msg_hook.get("stages") == ["commit-msg"], (
        "commit-msg-format 的 stages 必须为 ['commit-msg']"
    )
