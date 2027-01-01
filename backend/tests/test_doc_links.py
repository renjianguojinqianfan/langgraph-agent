"""Mechanical contract for ``scripts/check_doc_links.py``.

The gate used to be a human-run script: a Windows checkout accepted a link
whose spelling differed only in case, fenced code examples were scanned as
real links, and no test pinned either the judgement or its CI/pre-commit
wiring. These tests make the false-green cases fail first, then keep the
happy paths (anchors, encoded paths, nested directories) covered.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from backend.tests.conftest import load_pre_commit_hook, load_script_module

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check_doc_links.py"
DOCS_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "docs.yml"
DOCS_WORKFLOW_PATHS = [
    "**/*.md",
    "*.md",
    "lessons/**",
    "docs/**/*.json",
    "docs/**/*.txt",
    "scripts/check_doc_links.py",
    "scripts/check_no_machine_paths.py",
    "scripts/check_straight_quotes.py",
    "scripts/check_design_tokens.py",
    "backend/tests/test_doc_links.py",
    "backend/tests/test_straight_quotes.py",
    "backend/tests/test_doc_governance.py",
    ".github/workflows/docs.yml",
]

gate = load_script_module("check_doc_links", SCRIPT)


def _write_tree(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _run_gate(
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
    markdown: tuple[str, ...] = ("docs/page.md",),
) -> int:
    monkeypatch.setattr(gate, "ROOT", root)
    monkeypatch.setattr(
        gate, "tracked_markdown", lambda: [root / relative for relative in markdown]
    )
    return int(gate.main())


@pytest.mark.parametrize(
    ("link", "actual"),
    [
        ("target.md", "Target.md"),
        ("assets/guide.md", "Assets/guide.md"),
    ],
)
def test_case_mismatched_links_are_broken(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    link: str,
    actual: str,
) -> None:
    """Case must match on Linux and on case-insensitive Windows filesystems alike."""
    _write_tree(
        tmp_path,
        {
            "docs/page.md": f"[guide](../{link})",
            f"{actual}": "target",
        },
    )

    assert _run_gate(monkeypatch, tmp_path) == 1
    assert link in capsys.readouterr().out


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_links_inside_fenced_code_do_not_count(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fence: str,
) -> None:
    _write_tree(
        tmp_path,
        {
            "docs/page.md": (
                f"{fence}markdown\n[missing](../missing.md)\n{fence}\n\n"
                "Inline `[missing](../also-missing.md)` is example text.\n"
                "[guide](../assets/guide.md)\n"
            ),
            "assets/guide.md": "target",
        },
    )

    assert _run_gate(monkeypatch, tmp_path) == 0


def test_unpaired_inline_backticks_do_not_swallow_later_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_tree(
        tmp_path,
        {
            "docs/page.md": (
                "`前一段的孤反引号没有闭合\n"
                "[missing](../missing.md)\n"
                "后一段还有一个孤反引号 `\n"
            )
        },
    )

    assert _run_gate(monkeypatch, tmp_path) == 1
    assert "missing.md" in capsys.readouterr().out


def test_same_line_inline_code_is_still_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_tree(
        tmp_path,
        {
            "docs/page.md": (
                "Example: `[missing](../missing.md)` on one line.\n"
                "[guide](../assets/guide.md)\n"
            ),
            "assets/guide.md": "target",
        },
    )

    assert _run_gate(monkeypatch, tmp_path) == 0


def test_prose_with_backticks_is_not_a_fence_opening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_tree(
        tmp_path,
        {
            "docs/page.md": (
                "```inline``` 是散文，不是代码围栏。\n"
                "[missing](../missing.md)\n\n"
                "```\n"
            )
        },
    )

    assert _run_gate(monkeypatch, tmp_path) == 1
    assert "missing.md" in capsys.readouterr().out


def test_real_links_still_resolve_with_anchor_query_and_encoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_tree(
        tmp_path,
        {
            "docs/page.md": (
                "[guide](../assets/Some%20Guide.md?plain=1#L10)\n"
                "[anchor](#local-heading)\n"
                "[external](https://example.com/missing.md)\n"
            ),
            "assets/Some Guide.md": "target",
        },
    )

    assert _run_gate(monkeypatch, tmp_path) == 0


def test_missing_links_outside_code_are_still_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_tree(
        tmp_path,
        {
            "docs/page.md": "```\n[ignored](../ignored.md)\n```\n[missing](../missing.md)\n"
        },
    )

    assert _run_gate(monkeypatch, tmp_path) == 1
    assert "missing.md" in capsys.readouterr().out


def test_pre_commit_hook_covers_every_tracked_markdown_surface() -> None:
    hook = load_pre_commit_hook("doc-links")
    assert hook is not None, "Register check_doc_links.py as a pre-commit hook"
    assert hook["entry"] == ".venv314/Scripts/python.exe scripts/check_doc_links.py"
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
        "scripts/check_doc_links.py",
        "backend/tests/test_doc_links.py",
    ]
    missing = [path for path in covered if pattern.search(path) is None]
    assert not missing, f"doc-links hook misses tracked Markdown locations: {missing}"
    assert pattern.search("backend/core/agent/nodes.py") is None


def _workflow() -> dict[Any, Any]:
    loaded = yaml.safe_load(DOCS_WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_docs_workflow_covers_markdown_only_push_and_pull_request() -> None:
    workflow = _workflow()
    # PyYAML's YAML 1.1 parser reads the bare key ``on`` as boolean True.
    triggers = workflow.get("on", workflow.get(True))
    assert isinstance(triggers, dict), "docs workflow must run automatically"
    for event in ("push", "pull_request"):
        assert event in triggers
        assert triggers[event]["paths"] == DOCS_WORKFLOW_PATHS, (
            f"{event} paths must match the reviewed surface exactly"
        )

    commands = "\n".join(
        step.get("run", "")
        for job in workflow["jobs"].values()
        for step in job["steps"]
        if isinstance(step, dict)
    )
    for script in (
        "scripts/check_doc_links.py",
        "scripts/check_no_machine_paths.py",
        "scripts/check_straight_quotes.py",
        "scripts/check_design_tokens.py",
        "backend/tests/test_doc_governance.py",
    ):
        assert script in commands, f"docs workflow does not run {script}"
