"""C23 / D-14: Windows 冒烟 CI 清单与磁盘一致 + Windows-only 标记文件必须进清单。

冒烟清单以 ci.yml 的 backend-windows-smoke job 为唯一机械来源；AGENTS.md
只保留指向该 CI job 的指针，不再复制一份会漂移的命令清单。

两条腿都是纯文本解析，毫秒级、平台无关：

1. ci.yml 保留 backend-windows-smoke job，其 pytest 清单与磁盘集合一致；
2. D-14 标记扫描：backend/tests/test_*.py 里出现 os.name / sys.platform /
   WinDLL / taskkill 任一标记时，该文件必须已在清单。**唯一的例外通道**是
   _WINDOWS_ONLY_ALLOWLIST（路径 -> 非空理由；守卫自身也在其中）——不存在
   免扫名单 / 路径过滤，要豁免就必须写理由。

**盲区（有意写明，不宣称覆盖）**：扫描只看 backend/tests/test_*.py 的文本。
test_test_isolation.py 与 test_server_lock.py 自身不含这四类标记——它们的
Windows 分支分别在 conftest.py:98-105（os.name=="nt" 临时根探测）与
backend/server_lock.py:126-166（ctypes/WinDLL 分支，WinDLL 在 :144）；这两个
文件进清单靠 D-13 的单独 PR + 3 连跑证据，标记扫描覆盖不到它们，也不该被当成
它们已覆盖的证明。

另一处已知限制：ci.yml 的注释文件表位于 job key 之前，不在本守卫的解析面——
「pytest 命令里加了文件、注释表漏了理由行」不会红，只能人工核对；CI 集合
与标记扫描都管不到那张表。
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"

# 只匹配 pytest 命令行里的实参形态（backend/tests/<name>.py）；
# ci.yml job 注释与 AGENTS.md 正文里提到的文件名都不带这个前缀，天然不会误收。
_FILE_TOKEN = re.compile(r"backend/tests/[A-Za-z0-9_]+\.py")

# ci.yml 的 job 键（2 空格缩进）；steps / 注释行的缩进或首字符都不匹配。
_JOB_KEY = re.compile(r"^  [A-Za-z0-9_-]+:", re.MULTILINE)

# D-14：Windows-only 标记。子串扫描（含注释 / 文档字符串）是刻意的——出现在注释里
# 也说明该文件与平台分支有关；是否真的该进清单由白名单显式裁定，不静默放过。
_WINDOWS_ONLY_MARKERS = ("os.name", "sys.platform", "WinDLL", "taskkill")

# 已知「带标记但有意不进冒烟清单」的显式例外：repo 相对路径 -> 理由（必须非空）。
# 这是唯一的例外通道：当前 1 条（守卫自身）。新增例外必须写清为什么，理由由自测④钉住。
_WINDOWS_ONLY_ALLOWLIST: dict[str, str] = {
    "backend/tests/test_smoke_list_parity.py": (
        "守卫自身常量必然字面包含四个标记，扫描自己恒真，故豁免；改扫描面时须同步复核"
    ),
}


def _ci_windows_smoke_block() -> str:
    """ci.yml 里 backend-windows-smoke job 的整段文本（到下一个 job 键为止）。

    边界按「下一个 2 空格缩进的 job 键」扫描，不硬钉某个 job 名：中间插入
    新 job 不会静默扩块，既有 job 改名也不会炸出看不懂的 ValueError。
    """
    text = CI_YML.read_text(encoding="utf-8")
    start = text.index("  backend-windows-smoke:")
    boundary = _JOB_KEY.search(text, start + 1)
    assert boundary is not None, "ci.yml 里 backend-windows-smoke 之后找不到下一个 job 键"
    return text[start : boundary.start()]


def _smoke_files() -> set[str]:
    """ci.yml backend-windows-smoke job 里的测试文件。"""
    return set(_FILE_TOKEN.findall(_ci_windows_smoke_block()))


def _test_files() -> list[str]:
    """``backend/tests/test_*.py`` 的 repo 相对路径（posix 形态；全量在扫描面）。"""
    tests_dir = REPO_ROOT / "backend" / "tests"
    return sorted(
        path.relative_to(REPO_ROOT).as_posix() for path in tests_dir.glob("test_*.py")
    )


def _windows_only_markers(text: str) -> set[str]:
    """纯函数：文本里命中的 Windows-only 标记集合。"""
    return {marker for marker in _WINDOWS_ONLY_MARKERS if marker in text}


def _marker_scan_violations(
    texts: dict[str, str],
    smoke_files: set[str],
    allowlist: dict[str, str] | None = None,
) -> dict[str, set[str]]:
    """纯函数：带标记、但不在清单也不在白名单里的文件 -> 命中的标记集合。

    ``allowlist`` 省略时用模块级 ``_WINDOWS_ONLY_ALLOWLIST``；自测可注入合成表。
    """
    exempt = _WINDOWS_ONLY_ALLOWLIST if allowlist is None else allowlist
    violations: dict[str, set[str]] = {}
    for rel, text in texts.items():
        markers = _windows_only_markers(text)
        if markers and rel not in smoke_files and rel not in exempt:
            violations[rel] = markers
    return violations


def test_ci_workflow_declares_windows_smoke_job() -> None:
    ci = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    smoke = (ci.get("jobs") or {}).get("backend-windows-smoke")
    assert isinstance(smoke, dict) and smoke.get("steps"), (
        "ci.yml 必须保留 jobs['backend-windows-smoke'] 且带 steps；测试文件清单由 ci.yml 单一维护"
    )


def test_every_smoke_list_entry_exists_on_disk() -> None:
    smoke_files = _smoke_files()
    assert smoke_files, "ci.yml backend-windows-smoke job 里解析不到测试文件"
    missing = sorted(rel for rel in smoke_files if not (REPO_ROOT / rel).is_file())
    assert not missing, f"冒烟清单里的文件不存在：{missing}"


# ── D-14：Windows-only 标记扫描 ──────────────────────────────────────────

# 现状锚：这 6 个既有 marker 文件都已在清单里（自测③逐个验它们确实带标记）。
_EXPECTED_MARKER_FILES = frozenset(
    {
        "backend/tests/test_shell_tool.py",
        "backend/tests/test_gitignore_visibility.py",
        "backend/tests/test_p2_mcp.py",
        "backend/tests/test_static_guard.py",
        "backend/tests/test_workspace.py",
        "backend/tests/test_workspace_files_api.py",
    }
)


def test_marker_scan_flags_a_marked_file_missing_from_the_list() -> None:
    """自测①：合成「带标记但不在清单」必须报红（否则扫描是空转）。"""
    violations = _marker_scan_violations(
        {"backend/tests/test_not_listed.py": 'if os.name == "nt":\n    pass\n'},
        smoke_files=set(),
    )

    assert violations == {"backend/tests/test_not_listed.py": {"os.name"}}


def test_marker_scan_honours_the_explicit_allowlist() -> None:
    """自测②：白名单条目（路径 -> 理由）豁免；别的带标记文件仍然报红。"""
    allowlist = {"backend/tests/test_not_listed.py": "covered by conftest instead"}

    assert (
        _marker_scan_violations(
            {"backend/tests/test_not_listed.py": 'if os.name == "nt":\n    pass\n'},
            smoke_files=set(),
            allowlist=allowlist,
        )
        == {}
    )
    assert _marker_scan_violations(
        {"backend/tests/test_other.py": 'if sys.platform == "win32":\n    pass\n'},
        smoke_files=set(),
        allowlist=allowlist,
    ) == {"backend/tests/test_other.py": {"sys.platform"}}


def test_every_marker_file_is_covered_by_the_smoke_list() -> None:
    """自测③：6 个既有 marker 文件确带标记、确在清单里，且全仓无未覆盖违规。"""
    smoke = _smoke_files()
    texts = {
        rel: (REPO_ROOT / rel).read_text(encoding="utf-8") for rel in _test_files()
    }

    missing_from_list = sorted(_EXPECTED_MARKER_FILES - smoke)
    assert not missing_from_list, f"既有 marker 文件不在冒烟清单：{missing_from_list}"
    for rel in _EXPECTED_MARKER_FILES:
        assert rel in texts, f"锚点文件不存在：{rel}"
        assert _windows_only_markers(texts[rel]), f"{rel} 不再含 Windows-only 标记，请更新锚点"
    assert _marker_scan_violations(texts, smoke) == {}


def test_marker_scan_allowlist_entries_carry_a_reason() -> None:
    """自测④：白名单每个条目必须带非空理由（当前守卫自身这条即生效）。

    唯一的例外通道就是白名单，所以「空理由静默豁免」必须变红，否则扫描会被架空。
    """
    assert all(reason.strip() for reason in _WINDOWS_ONLY_ALLOWLIST.values())
