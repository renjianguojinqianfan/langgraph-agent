"""Offline governance guards for ADR/spec naming, status and CI wiring.

Checkers accept text or paths so each rule has a bad-sample test as well as a
real-repository assertion. Failures name the offending file and the fix.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Mapping

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ADR_DIR = REPO_ROOT / "docs" / "adr"
GOVERNED_DIRS = ("docs/adr", "docs/agents", "docs/specs")
_KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*\.md$")
_ADR = re.compile(r"^(\d{4})-[a-z0-9]+(-[a-z0-9]+)*\.md$")
_STATUS_WORD = re.compile(r"^(现役|部分退役|已退役)")
_SPEC_STATUS = re.compile(
    r"^>.*(?:已交付|已完成|已退役|已作废|退役提示|目标已由本次 grilling 确认"
    r"|状态[：:].*(?:进行中|未开工|草案))",
    re.MULTILINE,
)
_VENDOR_PREFIXES = (".qoder/", ".trae/", ".mimosa/")


def _frontmatter_status(text: str) -> str | None:
    if not text.startswith("---\n"):
        return None
    parts = text.split("---", 2)
    if len(parts) != 3:
        return None
    match = re.search(r"^status:\s*(.+?)\s*$", parts[1], re.MULTILINE)
    return match.group(1) if match else None


RESERVED_ADR_NUMBERS = frozenset({3, 4, 5, 6, 7})


def check_adr_filenames(filenames: list[str]) -> list[str]:
    """Names must be ADR-shaped and unique; deleted numbers stay unused gaps."""
    issues: list[str] = []
    numbers: list[int] = []
    for name in filenames:
        match = _ADR.fullmatch(name)
        if match is None:
            issues.append(f"docs/adr/{name}: ADR 文件名须匹配 ^\\d{{4}}-[a-z0-9]+(-[a-z0-9]+)*\\.md$；请改名")
        else:
            numbers.append(int(match.group(1)))
    if len(numbers) != len(set(numbers)):
        issues.append("docs/adr/: ADR 编号重复；每个编号只保留一个文件")
    reused = sorted(RESERVED_ADR_NUMBERS & set(numbers))
    if reused:
        issues.append(
            f"docs/adr/: 编号 {reused} 属已删除退役 ADR 的保留空号，永不复用；新篇取历史最大编号 + 1"
        )
    return issues


def _table_statuses(text: str) -> tuple[list[tuple[int, str]], list[str]]:
    rows: list[tuple[int, str]] = []
    issues: list[str] = []
    for line in text.splitlines()[:40]:
        if not line.lstrip("> ").startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().removeprefix(">").strip().strip("|").split("|")]
        numbers = [index for index, cell in enumerate(cells) if re.fullmatch(r"\d{4}", cell)]
        statuses = [index for index, cell in enumerate(cells) if _STATUS_WORD.match(cell)]
        if not numbers or not statuses:
            continue
        rows.append((int(cells[numbers[0]]), cells[statuses[0]]))
    if not rows:
        issues.append("docs/agents/domain.md: 文首 ADR 状态总表无法解析；保留四位数编号列与状态列")
    return rows, issues


def check_adr_statuses(frontmatters: Mapping[str, str], domain_text: str) -> list[str]:
    """ADR front matter and the domain table must agree after status normalization."""
    issues: list[str] = []
    actual: dict[int, str] = {}
    for name, text in frontmatters.items():
        match = _ADR.fullmatch(name)
        if match is None:
            continue
        raw = _frontmatter_status(text)
        if raw is None:
            issues.append(f"docs/adr/{name}: 缺 front matter status；请补 accepted / retired / superseded by ...")
            continue
        if raw.startswith("accepted"):
            status = "现役"
        elif raw.startswith("partially superseded"):
            status = "部分退役"
        elif raw.startswith("retired") or raw.startswith("superseded by"):
            status = "已退役"
        else:
            issues.append(f"docs/adr/{name}: 未知 status {raw!r}；请补 domain.md 状态总表")
            continue
        number = int(match.group(1))
        if number in actual:
            issues.append(f"docs/adr/{name}: 编号 {number:04d} 重复")
        actual[number] = status
    rows, table_issues = _table_statuses(domain_text)
    issues.extend(table_issues)
    expected: dict[int, str] = {}
    for number, status in rows:
        if number in expected:
            issues.append(f"docs/agents/domain.md: ADR {number:04d} 在状态总表重复")
        expected[number] = next(match.group(1) for match in [_STATUS_WORD.match(status)] if match)
    if set(actual) != set(expected):
        issues.append(
            f"docs/agents/domain.md: 状态总表编号 {sorted(expected)} 与 ADR 文件 {sorted(actual)} 不一致；请同步两处"
        )
    for number in sorted(set(actual) & set(expected)):
        if actual[number] != expected[number]:
            issues.append(
                f"docs/adr/{number:04d}-*.md / docs/agents/domain.md: status 分别为 "
                f"{actual[number]} / {expected[number]}；请同步状态总表"
            )
    return issues


def check_markdown_filenames(filenames: list[str]) -> list[str]:
    return [
        f"{name}: Markdown 文件名须为 kebab-case（^[a-z0-9]+(-[a-z0-9]+)*\\.md$）；请改名"
        for name in filenames
        if not _KEBAB.fullmatch(name)
    ]


def check_vendor_prefixes(paths: list[str]) -> list[str]:
    return [
        f"{path}: 文档不得跟踪到 .qoder/、.trae/、.mimosa/；请移到 docs/ 并取消跟踪"
        for path in paths
        if path.startswith(_VENDOR_PREFIXES)
    ]


def check_spec_status_heads(specs: Mapping[str, str]) -> list[str]:
    issues: list[str] = []
    for name, text in specs.items():
        head = "\n".join(text.splitlines()[:12])
        if not _SPEC_STATUS.search(head):
            issues.append(
                f"docs/specs/{name}: 前 12 行须含规范引用块状态头（> 状态：… 或生命周期提示）"
            )
    return issues


_EXPECTED_CI_PATHS = ["**", "!docs/**", "!*.md"]


def check_ci_trigger_paths(triggers: Mapping[str, Any]) -> list[str]:
    push = triggers.get("push", {}).get("paths")
    pull = triggers.get("pull_request", {}).get("paths")
    if not isinstance(push, list) or not isinstance(pull, list):
        return [".github/workflows/ci.yml: on.push.paths 与 on.pull_request.paths 必须都是列表，不能删掉白名单"]
    issues: list[str] = []
    if push != pull:
        issues.append(".github/workflows/ci.yml: on.push.paths 与 on.pull_request.paths 必须逐项相等；请同步两侧")
    if push != _EXPECTED_CI_PATHS:
        issues.append(
            f".github/workflows/ci.yml: paths 必须精确为 {_EXPECTED_CI_PATHS}（纯文档走 docs.yml，不开 architecture.md 主 CI 例外）"
        )
    return issues


def _real_adr_frontmatters() -> dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in ADR_DIR.glob("*.md")}


def _real_ci_triggers() -> Mapping[str, Any]:
    ci = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    return ci.get("on", ci.get(True))


def test_real_adr_filenames_are_valid_and_unique() -> None:
    assert check_adr_filenames([path.name for path in ADR_DIR.glob("*.md")]) == []


def test_real_adr_statuses_match_the_domain_table() -> None:
    assert check_adr_statuses(
        _real_adr_frontmatters(), (REPO_ROOT / "docs/agents/domain.md").read_text(encoding="utf-8")
    ) == []


def test_real_governed_markdown_filenames_are_kebab_case() -> None:
    names = [path.name for directory in GOVERNED_DIRS for path in (REPO_ROOT / directory).glob("*.md")]
    assert names, "治理目录没有 Markdown 文件，检查面可能失效"
    assert check_markdown_filenames(names) == []


_LIVE_SPEC_DONE_PREFIXES = ("已交付", "已完成", "已退役", "已作废")


def _live_status_head_is_done(line: str) -> bool:
    if "退役提示" in line or re.match(r"^>\s*\*\*(?:已退役|已作废)", line):
        return True
    match = re.search(r"状态[：:]\s*\**\s*(.+)", line)
    if not match:
        return False
    value = re.split(r"[（(，,。]", match.group(1), maxsplit=1)[0].strip()
    return value.startswith(_LIVE_SPEC_DONE_PREFIXES)


def check_live_specs_only(specs: Mapping[str, str]) -> list[str]:
    issues = check_spec_status_heads(specs)
    for name, text in specs.items():
        head_lines = text.splitlines()[:12]
        if any(_live_status_head_is_done(line) for line in head_lines if line.startswith(">")):
            issues.append(
                f"docs/specs/{name}: docs/specs 只放未交付的活 spec；已交付/退役 spec 删除正文留 git 历史"
            )
    return issues


def test_real_specs_hold_only_live_designs() -> None:
    specs = {path.name: path.read_text(encoding="utf-8") for path in (REPO_ROOT / "docs/specs").glob("*.md")}
    assert check_live_specs_only(specs) == []


def test_live_spec_guard_rejects_delivered_or_retired_specs() -> None:
    for bad_head in (
        "> 状态：**已交付**",
        "> 状态：**已完成**",
        "> 状态：已退役",
        "> 退役提示：旧方案作废",
        "> 状态：已作废",
    ):
        sample = f"# Title\n\n{bad_head}\n"
        assert check_live_specs_only({"old.md": sample})
    for good_head in ("> 状态：未开工", "> 状态：草案", "> 状态：进行中"):
        sample = f"# Title\n\n{good_head}\n"
        assert check_live_specs_only({"live.md": sample}) == []
    assert check_live_specs_only({"missing-head.md": "# Title\n\n正文无状态头\n"})


def test_live_spec_guard_allows_dependency_mentions_and_catches_retired_forms() -> None:
    for good in (
        "# T\n\n> 状态：草案（前置鉴权模块已交付）\n",
        "# T\n\n> 状态：草案\n> 本方案基于已完成的鉴权模块扩展\n",
        "# T\n\n> 状态：进行中（设计已完成，开发中）\n",
    ):
        assert check_live_specs_only({"live.md": good}) == []
    for bad in (
        "# T\n\n> **2026-10-20 退役提示**：旧方案\n",
        "# T\n\n> **已退役（2026-10-20）**：方案\n",
        "# T\n\n> 状态：已交付（2026-11-20）\n",
    ):
        assert check_live_specs_only({"old.md": bad})


def test_real_ci_trigger_paths_match_and_exclude_docs() -> None:
    assert check_ci_trigger_paths(_real_ci_triggers()) == []


def test_no_vendor_agent_directory_is_tracked() -> None:
    result = subprocess.run(
        ["git", "ls-files", ".qoder/", ".trae/", ".mimosa/"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert check_vendor_prefixes(result.stdout.splitlines()) == []


@pytest.mark.parametrize(
    "filenames",
    [
        ["0002-Bad_Name.md"],
        ["0001-first.md", "0001-second.md"],
    ],
)
def test_bad_adr_filename_samples_fail(filenames: list[str]) -> None:
    issues = check_adr_filenames(filenames)
    assert issues
    assert all("docs/adr/" in issue for issue in issues)


def test_adr_non_reserved_number_gap_sample_passes() -> None:
    assert check_adr_filenames(["0001-valid.md", "0008-gap.md"]) == []


def test_adr_deleted_numbers_cannot_be_reused() -> None:
    for number in (3, 4, 5, 6, 7):
        issues = check_adr_filenames(["0001-valid.md", f"{number:04d}-reused.md"])
        assert issues and any("永不复用" in issue for issue in issues)


def _frontmatter_mapping(text: str) -> Mapping[str, Any]:
    parts = text.split("---", 2)
    if len(parts) != 3:
        return {}
    try:
        data = yaml.safe_load(parts[1])
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def check_adr_relations(frontmatters: Mapping[str, str]) -> list[str]:
    issues: list[str] = []
    parsed: dict[str, tuple[set[str], set[str]]] = {}
    for name, text in frontmatters.items():
        match = _ADR.fullmatch(name)
        if not match:
            continue
        num = match.group(1)
        data = _frontmatter_mapping(text)
        raw_amends = data.get("amends")
        raw_amended_by = data.get("amended_by")
        if not isinstance(raw_amends, list) or not isinstance(raw_amended_by, list):
            issues.append(f"docs/adr/{name}: front matter 必须有 amends / amended_by 列表（空关系写 []）")
            continue
        valid = True
        for field, values in (("amends", raw_amends), ("amended_by", raw_amended_by)):
            for value in values:
                if not isinstance(value, str) or not re.fullmatch(r"\d{4}", value):
                    issues.append(f"docs/adr/{name}: {field} 成员 {value!r} 必须是加引号的四位编号字符串")
                    valid = False
            if all(isinstance(v, str) for v in values) and len(values) != len(set(values)):
                issues.append(f"docs/adr/{name}: {field} 有重复编号")
                valid = False
        if valid:
            amends_set = set(raw_amends)
            amended_set = set(raw_amended_by)
            if num in amends_set or num in amended_set:
                issues.append(f"docs/adr/{name}: amends/amended_by 不得引用自身编号 {num}")
            parsed[num] = (amends_set, amended_set)
    existing_nums = {m.group(1) for name in frontmatters if (m := _ADR.fullmatch(name))}
    for num, (amends_set, amended_set) in parsed.items():
        for target in sorted(amends_set - existing_nums):
            issues.append(f"docs/adr/{num}: amends 指向不存在的 ADR 编号 {target}")
        for target in sorted(amended_set - existing_nums):
            issues.append(f"docs/adr/{num}: amended_by 指向不存在的 ADR 编号 {target}")
        for target in sorted(amends_set & set(parsed)):
            if num not in parsed[target][1]:
                issues.append(f"docs/adr/{num}: amends {target}，但 {target} 的 amended_by 未回指 {num}（补双向关系）")
        for target in sorted(amended_set & set(parsed)):
            if num not in parsed[target][0]:
                issues.append(f"docs/adr/{num}: amended_by {target}，但 {target} 的 amends 未回指 {num}（补双向关系）")
    return issues


def test_real_adr_relations_are_reciprocal_and_exist() -> None:
    assert check_adr_relations(_real_adr_frontmatters()) == []


def test_adr_relation_guard_rejects_bad_relations() -> None:
    def fm(amends: str, amended_by: str) -> str:
        return f"---\nstatus: accepted\namends: {amends}\namended_by: {amended_by}\n---\n"

    good = {
        "0008-a.md": fm("[]", '["0010"]'),
        "0010-b.md": fm('["0008"]', "[]"),
    }
    assert check_adr_relations(good) == []
    bad_samples = [
        {"0008-a.md": fm('["0010"]', "[]"), "0010-b.md": fm("[]", "[]")},
        {"0008-a.md": fm('["9999"]', "[]")},
        {"0008-a.md": "---\nstatus: accepted\n---\n"},
        {"0008-a.md": fm('["0008"]', "[]")},
        {"0008-a.md": fm('[0010]', "[]"), "0010-b.md": fm("[]", '[0008]')},
    ]
    for sample in bad_samples:
        assert check_adr_relations(sample), sample


def test_adr_relation_guard_diagnostics_distinguish_invalid_from_missing() -> None:
    def fm(amends: str, amended_by: str) -> str:
        return f"---\nstatus: accepted\namends: {amends}\namended_by: {amended_by}\n---\n"

    issues = check_adr_relations({"0008-a.md": fm('["0014"]', "[]"), "0014-b.md": fm("[14]", "[]")})
    assert issues
    assert not any("0014" in issue and "不存在" in issue for issue in issues)

    broken_yaml = check_adr_relations({"0008-a.md": "---\nstatus: [broken\n---\n"})
    assert broken_yaml and any("0008-a.md" in issue for issue in broken_yaml)


def test_adr_status_mismatch_sample_fails() -> None:
    domain = "> | ADR | 状态 |\n> | 0001 | 已退役 |\n"
    issues = check_adr_statuses({"0001-example.md": "---\nstatus: accepted\n---\n"}, domain)
    assert issues and any("docs/adr/0001" in issue for issue in issues)


def test_adr_status_duplicate_sample_fails() -> None:
    domain = "> | ADR | 状态 |\n> | 0001 | 现役 |\n> | 0001 | 已退役 |\n"
    assert any("重复" in issue for issue in check_adr_statuses({}, domain))


def test_bad_markdown_filename_samples_fail() -> None:
    issues = check_markdown_filenames(["Good_name.md", "UPPER.md"])
    assert len(issues) == 2 and all("kebab-case" in issue for issue in issues)


def test_vendor_prefix_sample_fails() -> None:
    issues = check_vendor_prefixes([".qoder/rules.md", ".trae/note.md", ".mimosa/readme.md"])
    assert len(issues) == 3 and all("docs/" in issue for issue in issues)


def test_spec_without_status_head_fails() -> None:
    issues = check_spec_status_heads({"example.md": "# Title\n\n> 目标已确认\n"})
    assert issues and "docs/specs/example.md" in issues[0] and "状态头" in issues[0]


def test_spec_status_keyword_matrix_is_covered() -> None:
    for status in ("已交付", "已完成", "已退役", "已作废", "退役提示"):
        assert check_spec_status_heads({"example.md": f"# Title\n\n> {status}\n"}) == []
    for live in ("草案", "进行中", "未开工"):
        assert check_spec_status_heads({"example.md": f"# Title\n\n> 状态：{live}\n"}) == []
    assert check_spec_status_heads({"example.md": "# Title\n\n正文说部分依赖已交付，但无引用状态行\n"}) != []


def test_existing_spec_grilling_decision_phrase_is_accepted() -> None:
    assert check_spec_status_heads({"example.md": "# Title\n\n> 目标已由本次 grilling 确认\n"}) == []


def test_ci_trigger_drift_and_wrong_paths_fail() -> None:
    issues = check_ci_trigger_paths(
        {"push": {"paths": ["**"]}, "pull_request": {"paths": ["**", "!docs/**"]}}
    )
    assert any("sync" in issue or "相等" in issue for issue in issues)
    assert check_ci_trigger_paths(
        {"push": {"paths": ["**"]}, "pull_request": {"paths": ["**"]}}
    )


def test_ci_trigger_paths_removed_or_misordered_fails() -> None:
    none_paths = {"push": {"paths": None}, "pull_request": {"paths": None}}
    assert check_ci_trigger_paths(none_paths)
    for bad in (
        ["!docs/**", "**", "!*.md"],
        ["**", "!docs/**"],
        ["**", "!docs/**", "!*.md", "docs/architecture.md"],
    ):
        assert check_ci_trigger_paths({"push": {"paths": bad}, "pull_request": {"paths": bad}})
