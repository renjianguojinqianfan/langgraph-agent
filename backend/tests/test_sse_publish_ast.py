"""SSE 发布点与前端注册表的直接机械比对（后端 AST 路径，不解析说明文档表格）。

``frontend/scripts/check-sse-event-registry.mjs`` 用正则认后端发布点；本文件解析
``backend/`` 非测试码的语法树，枚举字符串字面量类型实参，直接断言它与前端
``EVENT_TYPES`` / ``SSEventType`` / ``EVENT_LABELS`` 对齐，不依赖 Markdown 文档里的表。
类型经变量名传入的发布会漏出字符串枚举——所以事件类型必须写字符串字面量。
``trace_end`` 只直写 trace JSONL、不经 EventBus，只允许出现在 ``SSEventType`` 联合里。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import yaml

from backend.tests.conftest import load_pre_commit_hook

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
TRACE_MODULE = BACKEND_DIR / "services" / "trace.py"
FRONTEND_USE_SSE = REPO_ROOT / "frontend" / "src" / "hooks" / "useSSE.ts"
FRONTEND_TYPES = REPO_ROOT / "frontend" / "src" / "types" / "index.ts"
FRONTEND_EVENT_LABELS = REPO_ROOT / "frontend" / "src" / "lib" / "eventLabels.ts"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"

_TS_LINE_COMMENT = re.compile(r"//[^\n]*")
_EVENT_TYPES_BLOCK = re.compile(r"const EVENT_TYPES: SSEventType\[\] = \[(.*?)\];", re.DOTALL)
_SSEVENT_TYPE_UNION_BLOCK = re.compile(r"export type SSEventType =(.*?);", re.DOTALL)
_EVENT_LABELS_BLOCK = re.compile(r"const EVENT_LABELS[^=]*= \{(.*?)\};", re.DOTALL)

# 三种现役发布形状 → 类型实参在 AST 里的落点。
# `_publish` / `publish`：位置实参的下标（EventBus.publish 的首参是 task_id，
# 类型永远在第二位——锚在形参位置上，才不会把「第一个字符串」当成类型）。
_PUBLISH_ARG_POSITION = {"_publish": 0, "publish": 1}
# `sse_format`：首参是 dict 字面量，类型不在位置上、在 `"type"` 键上，走单独那条分支。
_DICT_TYPE_CALLEE = "sse_format"



def _backend_source_files() -> list[Path]:
    """``backend/`` 的非测试 .py（跳过 ``tests/`` 与 ``__pycache__``，口径同 .mjs）。"""
    files: list[Path] = []
    for path in sorted(BACKEND_DIR.rglob("*.py")):
        parts = path.relative_to(BACKEND_DIR).parts
        if "tests" in parts or "__pycache__" in parts:
            continue
        files.append(path)
    return files


def _callee_name(call: ast.Call) -> str | None:
    """``self.tm.event_bus.publish(...)`` 认最后那截属性名，与 .mjs 的正则同判据。"""
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _str_literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _type_from_dict(node: ast.Dict) -> str | None:
    """dict 字面量里 ``"type"`` 键的字符串字面量值（SSE 帧与 trace 记录共用这个形状）。"""
    for key, value in zip(node.keys, node.values):
        if _str_literal(key) == "type":
            return _str_literal(value)
    return None


def _event_type_of(call: ast.Call) -> str | None:
    """一个 publish 形状调用里的字符串字面量类型实参；取不到就返回 None（不计入）。"""
    name = _callee_name(call)
    if name is None:
        return None
    if name == _DICT_TYPE_CALLEE:  # sse_format({"type": "x", ...})
        for arg in call.args:
            if isinstance(arg, ast.Dict):
                return _type_from_dict(arg)
        return None
    position = _PUBLISH_ARG_POSITION.get(name)
    if position is None or len(call.args) <= position:
        return None
    return _str_literal(call.args[position])


def _publish_points() -> dict[str, list[str]]:
    """事件类型 → 发布点 ``file:line`` 列表（多发布点同类型是常态，取证时一眼可见）。"""
    points: dict[str, list[str]] = {}
    for path in _backend_source_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            event_type = _event_type_of(node)
            if event_type is None:
                continue
            points.setdefault(event_type, []).append(f"{rel}:{node.lineno}")
    return points


def _assert_registries_aligned(
    backend: set[str],
    event_types: set[str],
    trace_only: set[str],
    union: set[str],
    labels: set[str],
) -> None:
    assert backend, "后端一个 SSE 发布点都没枚举到——AST 解析器失效，不能让守卫空跑"
    assert event_types, "EVENT_TYPES 一个成员都没解析到——前端订阅表被改名或清空"
    assert backend == event_types, (
        "后端发布点与前端 EVENT_TYPES 漂移："
        f"后端有、前端没订阅 {sorted(backend - event_types)}；"
        f"前端多出、后端无发布点 {sorted(event_types - backend)}"
    )
    assert trace_only == {"trace_end"}, (
        f"trace.py 的直写类型面与本测试口径不符：{sorted(trace_only)}"
        "——trace 独有类型必须显式、只能是不经 EventBus 的 trace_end"
    )
    assert union == event_types | trace_only, (
        "SSEventType 联合必须恰好覆盖 EVENT_TYPES + trace 独有类型："
        f"联合缺少 {sorted((event_types | trace_only) - union)}；"
        f"联合多出 {sorted(union - (event_types | trace_only))}"
    )
    assert labels == event_types, (
        "EVENT_LABELS 键集与 EVENT_TYPES 漂移："
        f"缺标签 {sorted(event_types - labels)}（事件页会静默显示英文类型名）；"
        f"多标签 {sorted(labels - event_types)}（订阅面上没有的类型）"
    )


def _trace_file_only_types() -> list[str]:
    """只写进 trace JSONL、从不进 EventBus 的类型（``trace.py`` 里的 dict 字面量）。"""
    tree = ast.parse(TRACE_MODULE.read_text(encoding="utf-8"), filename="backend/services/trace.py")
    types: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            literal = _type_from_dict(node)
            if literal is not None:
                types.append(literal)
    return types


def _unique_items(name: str, items: list[str]) -> set[str]:
    """成集前先抓重复条目（与 .mjs 的 ``unique()`` 同口径）。

    ``set`` 会静默吞掉重复：同一事件挂两次，``addEventListener`` 就派发两次，
    时间线里出现两行；联合成员重复 TS 也会静默去重。所以重复必须在这里明说。
    """
    seen: set[str] = set()
    duplicates: list[str] = []
    for item in items:
        if item in seen and item not in duplicates:
            duplicates.append(item)
        seen.add(item)
    if duplicates:
        raise AssertionError(f"{name} 有重复条目：{', '.join(duplicates)}")
    return seen


def _frontend_block_types(
    path: Path,
    block: re.Pattern[str],
    member: re.Pattern[str],
    label: str,
) -> list[str]:
    """前端 TS 文件里某个块的字面量成员；块缺失或空解析时直接失败，不放守卫空跑。"""
    source = _TS_LINE_COMMENT.sub("", path.read_text(encoding="utf-8"))
    match = block.search(source)
    if match is None:
        raise AssertionError(f"{path.relative_to(REPO_ROOT).as_posix()} 里找不到 {label} 块")
    types = member.findall(match.group(1))
    if not types:
        raise AssertionError(f"{path.relative_to(REPO_ROOT).as_posix()} 的 {label} 块一行都没解析到")
    return types


def _frontend_event_types() -> list[str]:
    """``useSSE.ts`` 的 ``EVENT_TYPES`` 数组成员（与 .mjs 的断言 1 同口径）。"""
    return _frontend_block_types(
        FRONTEND_USE_SSE,
        _EVENT_TYPES_BLOCK,
        re.compile(r'"([a-z_]+)"'),
        "EVENT_TYPES 数组",
    )


def _frontend_union_types() -> list[str]:
    """``types/index.ts`` 的 ``SSEventType`` 联合成员（与 .mjs 的断言 2 同口径）。"""
    return _frontend_block_types(
        FRONTEND_TYPES,
        _SSEVENT_TYPE_UNION_BLOCK,
        re.compile(r'\|\s*"([a-z_]+)"'),
        "SSEventType 联合",
    )


def _frontend_event_labels() -> list[str]:
    """``eventLabels.ts`` 的 ``EVENT_LABELS`` 键集（与 .mjs 的断言 3 同口径）。"""
    return _frontend_block_types(
        FRONTEND_EVENT_LABELS,
        _EVENT_LABELS_BLOCK,
        re.compile(r"^\s*([a-z_]+):", re.MULTILINE),
        "EVENT_LABELS 表",
    )


def test_registry_alignment_guard_rejects_drift() -> None:
    good: tuple[set[str], ...] = ({"a"}, {"a"}, {"trace_end"}, {"a", "trace_end"}, {"a"})
    _assert_registries_aligned(*good)
    bad_cases = (
        ({"a", "b"}, {"a"}, {"trace_end"}, {"a", "trace_end"}, {"a"}),
        ({"a"}, {"a", "b"}, {"trace_end"}, {"a", "b", "trace_end"}, {"a", "b"}),
        ({"a"}, {"a"}, {"trace_end"}, {"a"}, {"a"}),
        ({"a"}, {"a"}, {"trace_end"}, {"a", "trace_end"}, {"a", "ghost"}),
    )
    for args in bad_cases:
        with pytest.raises(AssertionError):
            _assert_registries_aligned(*args)


def test_trace_only_types_are_not_publish_points() -> None:
    """trace 独有类型（``trace_end``）留在 trace JSONL，不进 EventBus 发布点或订阅表。"""
    trace_only = _unique_items("trace 文件独有类型", _trace_file_only_types())
    assert trace_only == {"trace_end"}, f"trace.py 的直写类型面与本测试口径不符：{sorted(trace_only)}"
    assert not (trace_only & set(_publish_points())), (
        f"trace 独有类型出现在 EventBus 发布点里：{sorted(trace_only & set(_publish_points()))}"
        "——它已不再是只写 JSONL 的那条，须同步前端订阅表"
    )


def test_frontend_registries_match_backend_publish_points() -> None:
    """pytest 第二路径守完整词汇表：发布点、订阅表、联合、标签与 trace 独有类型。"""
    backend = set(_publish_points())
    event_types = _unique_items("EVENT_TYPES", _frontend_event_types())
    trace_only = _unique_items("trace 文件独有类型", _trace_file_only_types())
    union = _unique_items("SSEventType 联合", _frontend_union_types())
    labels = _unique_items("EVENT_LABELS", _frontend_event_labels())

    _assert_registries_aligned(backend, event_types, trace_only, union, labels)


def test_unique_items_rejects_duplicate_entries() -> None:
    """重复条目必须在成集前报红并点名重复项（与 .mjs 的 unique() 同口径）。"""
    assert _unique_items("EVENT_TYPES", ["a", "b"]) == {"a", "b"}
    with pytest.raises(AssertionError, match="EVENT_TYPES 有重复条目：a"):
        _unique_items("EVENT_TYPES", ["a", "b", "a"])


def test_sse_event_gate_is_wired_into_ci_and_pre_commit() -> None:
    """守卫本身必须被跑：CI 跑 ``npm run check:sse``，提交钩子指向同一脚本。"""
    ci = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    commands = "\n".join(
        step.get("run", "")
        for step in ci["jobs"]["frontend-build"]["steps"]
        if isinstance(step, dict)
    )
    assert "npm run check:sse" in commands, "ci.yml frontend-build 不再运行 npm run check:sse"

    hook = load_pre_commit_hook("sse-event-gate")
    assert hook is not None, "pre-commit 缺 sse-event-gate 钩子（守卫退化成手动脚本）"
    assert hook["entry"] == "node frontend/scripts/check-sse-event-registry.mjs"
    assert hook["language"] == "system"
    assert hook["pass_filenames"] is False
    pattern = re.compile(hook["files"])
    for rel in (
        "backend/services/task_manager.py",
        "frontend/src/hooks/useSSE.ts",
        "frontend/src/types/index.ts",
        "frontend/src/lib/eventLabels.ts",
    ):
        assert pattern.search(rel), f"sse-event-gate 的 files 正则没覆盖 {rel}"
    assert not pattern.search("docs/architecture.md"), (
        "sse-event-gate 不应再把 docs/architecture.md 绑进 SSE 守卫（文档不是事件源）"
    )
