"""Checkpoint persistence spot-checks (spec Issue #4, testing layer 2).

These tests pin down the fragile links of the checkpoint wiring without
going through the full graph:

1. The saver round-trip under the project's ``thread_id = task_id``
   convention, including cross-thread isolation.
2. The serialization round-trip of a fully-populated :class:`AgentState`
   (sentinel against future non-serializable state fields).
3. The pre-migration store guard (Issue #7): a checkpoint file written before
   the langgraph 0.2 -> 1.2.x migration must be detected, warned about and
   refused at mount time instead of being silently trusted.

They deliberately use the real SqliteSaver (temp file) rather than
MemorySaver so the on-disk format and connection semantics are exercised.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from backend.api.schemas import ChatTurn, Task, TaskStatus
from backend.core.agent.state import AgentState
from backend.core.llm.client import MockLLMClient
from backend.core.tools.base import BaseTool, ToolResult
from backend.services.event_bus import EventBus
from backend.services.model_store import ModelStore
from backend.services.persistence import Persistence
from backend.services.task_manager import CHECKPOINT_FORMAT_VERSION, TaskManager
from backend.tests.conftest import make_manager, make_settings


@pytest.fixture
def saver(tmp_path):
    """A real SqliteSaver rooted at a throwaway file (sync usage).

    Note: the ``with`` form closes the connection on exit — correct for a
    test, but production must construct the saver over its own long-lived
    ``sqlite3.connect(...)`` instead of borrowing this context manager.
    """
    conn_path = tmp_path / "checkpoints.sqlite"
    with SqliteSaver.from_conn_string(str(conn_path)) as saver:
        yield saver


@dataclasses.dataclass
class _ReplayTrap:
    """Serializes fine; rebuilding it from the stored fields raises."""

    value: str

    def __post_init__(self) -> None:
        if self.value == "boom":
            raise ValueError("stored fields rejected on replay")


def _config(task_id: str) -> Dict[str, Any]:
    """The project-wide convention: thread_id == task_id."""
    return {"configurable": {"thread_id": task_id}}


def _full_state() -> AgentState:
    return {
        "task_id": "t-full",
        "mode": "build",
        "messages": [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]},
            {"role": "tool", "tool_call_id": "c1", "content": '{"ok": true}'},
        ],
        "plan_text": "# Plan\n\n1. do a thing",
        "plan_version": 1,
        "plan_hash": "h",
        "steps": [{"index": 0, "action": "tool_call", "tool": "web_search"}],
        "status": "RUNNING",
        "stop_requested": False,
        "round_no": 1,
        "step_index": 3,
        "round_steps": 2,
        "final_answer": "",
        "stop_reason": "",
        "skill_injections": [],
        "error": "",
        "compressed": False,
        "context_tokens": 512,
        "_last_action": "tool_done",
        "_current_tool_calls": [],
        "subtasks": [],
    }


def test_full_state_populates_every_agent_state_field() -> None:
    expected = set(AgentState.__annotations__)
    missing = expected - _full_state().keys()
    unexpected = _full_state().keys() - expected
    assert not missing and not unexpected, (
        f"_full_state() 与 AgentState 顶层字段不一致；"
        f"缺失 {sorted(missing)}，多余 {sorted(unexpected)}；请同步 backend/tests/test_checkpointer.py"
    )


class TestCheckpointRoundTrip:
    def test_put_then_get_returns_identical_state_via_graph_state_channel(
        self, saver
    ):
        """A state saved under our thread_id convention comes back intact.

        We exercise the saver through a minimal StateGraph because channel
        values are what the resume path actually reads back — raw saver.put
        calls bypass langgraph's checkpoint envelope formatting.
        """
        from langgraph.graph import END, START, StateGraph

        class _S(AgentState):
            pass

        def echo(state: AgentState) -> dict:
            return {}

        g = StateGraph(_S)
        g.add_node("echo", echo)
        g.add_edge(START, "echo")
        g.add_edge("echo", END)
        app = g.compile(checkpointer=saver)

        state = _full_state()
        task_id = state["task_id"]
        app.invoke(state, _config(task_id))

        snap = app.get_state(_config(task_id))
        assert snap is not None
        values = dict(snap.values)
        for key, expected in state.items():
            assert values.get(key) == expected, f"field {key!r} lost in round-trip"

    def test_threads_are_isolated(self, saver):
        """Two threads never see each other's checkpoints."""
        from langgraph.graph import END, START, StateGraph

        class _S(AgentState):
            pass

        def mark(state: AgentState) -> dict:
            return {"final_answer": f"answer-of-{state['task_id']}"}

        g = StateGraph(_S)
        g.add_node("mark", mark)
        g.add_edge(START, "mark")
        g.add_edge("mark", END)
        app = g.compile(checkpointer=saver)

        app.invoke({"task_id": "t-a"}, _config("t-a"))
        app.invoke({"task_id": "t-b"}, _config("t-b"))

        sa = app.get_state(_config("t-a"))
        sb = app.get_state(_config("t-b"))
        assert sa.values["final_answer"] == "answer-of-t-a"
        assert sb.values["final_answer"] == "answer-of-t-b"

    def test_resume_invoke_none_continues_from_checkpoint(self, saver):
        """invoke(None, config) resumes without re-running completed work."""
        from langgraph.graph import END, START, StateGraph

        calls = {"n": 0}

        class _S(AgentState):
            pass

        def count(state: AgentState) -> dict:
            calls["n"] += 1
            return {}

        g = StateGraph(_S)
        g.add_node("count", count)
        g.add_edge(START, "count")
        g.add_edge("count", END)
        app = g.compile(checkpointer=saver)

        cfg = _config("t-resume")
        app.invoke({"task_id": "t-resume"}, cfg)
        assert calls["n"] == 1

        # Resuming a finished graph must not re-execute completed nodes.
        app.invoke(None, cfg)
        assert calls["n"] == 1


class TestEmptyStateRoundTrip:
    def test_minimal_state_survives_round_trip(self, saver):
        """A bare-bones state (only task_id) does not crash the checkpoint."""
        from langgraph.graph import END, START, StateGraph

        class _S(AgentState):
            pass

        g = StateGraph(_S)
        g.add_node("noop", lambda s: {})
        g.add_edge(START, "noop")
        g.add_edge("noop", END)
        app = g.compile(checkpointer=saver)

        cfg = _config("t-empty")
        app.invoke({"task_id": "t-empty"}, cfg)
        snap = app.get_state(cfg)
        assert snap.values.get("task_id") == "t-empty"


class TestAgentStateSerde:
    """Sentinel: the saver's serde pipeline must swallow a fully-populated AgentState.

    If someone ever adds a non-serializable field (client instance, lock,
    file handle) to AgentState, these tests are the tripwire.
    """

    def test_full_agentstate_round_trips_through_saver_serde(self, saver):
        from langgraph.graph import END, START, StateGraph

        class _S(AgentState):
            pass

        captured: Dict[str, Any] = {}

        def capture(state: AgentState) -> dict:
            captured.update(state)  # what the node actually received
            return {}  # write nothing back: keep the input state as the checkpoint

        g = StateGraph(_S)
        g.add_node("capture", capture)
        g.add_edge(START, "capture")
        g.add_edge("capture", END)
        app = g.compile(checkpointer=saver)

        state = _full_state()
        cfg = _config(state["task_id"])
        app.invoke(state, cfg)

        # The node must receive every field intact (pre-serialization).
        assert dict(captured) == {k: v for k, v in state.items()}

        snap = app.get_state(cfg)
        # Every input field must survive the serialize -> deserialize cycle
        # and reach the checkpoint snapshot unchanged.
        for key, expected in state.items():
            actual = snap.values.get(key)
            assert actual == expected, (
                f"field {key!r} changed across saver serde: {actual!r} != {expected!r}"
            )

    def test_unserializable_value_is_dropped_by_serde_documented(self, saver):
        """Documented behavior: langgraph's serde silently DROPS values it
        cannot serialize (e.g. threading.Lock) instead of raising.

        This is a real corruption risk for resumed tasks — recorded here so
        the behavior is pinned and noticed if it ever changes. The project
        guard is convention: AgentState stays JSON-safe (see spec Issue #4).
        """
        from langgraph.graph import END, START, StateGraph

        class _S(AgentState):
            pass

        lock = __import__("threading").Lock()

        def bad(state: AgentState) -> dict:
            return {"_secret_lock": lock}  # not a declared AgentState field

        g = StateGraph(_S)
        g.add_node("bad", bad)
        g.add_edge(START, "bad")
        g.add_edge("bad", END)
        app = g.compile(checkpointer=saver)

        cfg = _config("t-bad")
        app.invoke({"task_id": "t-bad"}, cfg)  # must not crash
        snap = app.get_state(cfg)
        # The unusable value did not survive: either absent or still the live
        # object it started as — never a corrupted re-hydrated copy.
        stored = snap.values.get("_secret_lock")
        assert stored is None or stored is lock

    def test_unreconstructable_value_keeps_serialized_payload(self, saver):
        """checkpoint 4.3.0 (#9251): a value that serializes but fails to
        rebuild on load comes back as its serialized payload, not None.

        Exercised at the serde layer: the graph drops undeclared channels
        before they reach the checkpointer, so a graph-level write would not
        hit this path. None would silently erase the value from resumed state.
        """
        trap = _ReplayTrap("payload")
        trap.value = "boom"  # construction succeeded; rebuilding from the stored fields raises
        restored = saver.serde.loads_typed(saver.serde.dumps_typed(trap))
        assert restored == {"value": "boom"}


# ── Issue #7：迁移前遗留 checkpoint 库的启动检测 ─────────────────────
#
# 上游 sqlite saver 不带 schema 版本表（2.0.11 与 3.1.1 的建表 SQL 逐字符相同），
# 所以「这个库是升级前写的」只能靠本仓库自己打的标记识别：
# ``PRAGMA user_version == CHECKPOINT_FORMAT_VERSION``。判定规则与理由见
# docs/migration-langgraph-1x.md §2.4。

#: langgraph-checkpoint-sqlite 2.0.11 ``SqliteSaver.setup()`` 的建表 SQL 原文。
_LEGACY_SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS checkpoints (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    parent_checkpoint_id TEXT,
    type TEXT,
    checkpoint BLOB,
    metadata BLOB,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
);
CREATE TABLE IF NOT EXISTS writes (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    channel TEXT NOT NULL,
    type TEXT,
    value BLOB,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);
"""


def _user_version(db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _stamp(db_path: Path, version: int) -> None:
    """伪造一个格式标记（模拟另一个版本的代码写过的库）。"""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(f"PRAGMA user_version = {int(version)}")
        conn.commit()
    finally:
        conn.close()


def _write_legacy_store(db_path: Path, rows: int = 1) -> Path:
    """造一个「迁移前写的」checkpoint 库：2.0.11 的两张表 + ``rows`` 行快照。

    ``PRAGMA user_version`` 保持 sqlite 默认的 0 —— 这正是检测的判据：本仓库
    挂载成功后会把它打成 ``CHECKPOINT_FORMAT_VERSION``，而迁移前的文件不可能有。
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(_LEGACY_SCHEMA)
        for i in range(rows):
            conn.execute(
                "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id,"
                " parent_checkpoint_id, type, checkpoint, metadata)"
                " VALUES (?, '', ?, NULL, 'msgpack', NULL, NULL)",
                (f"legacy-{i}", f"1ef00000-0000-0000-0000-{i:012d}"),
            )
        conn.commit()
    finally:
        conn.close()
    assert _user_version(db_path) == 0, "fixture 必须造出未打标的库"
    return db_path


class _LogCollector(logging.Handler):
    """``get_logger()`` 把 propagate 关掉了，pytest 的 caplog 收不到这些记录，
    因此直接把 handler 挂在目标 logger 上。"""

    def __init__(self) -> None:
        super().__init__()
        self.records: List[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def messages(self, min_level: int = logging.ERROR) -> List[str]:
        return [r.getMessage() for r in self.records if r.levelno >= min_level]


@pytest.fixture
def tm_logs():
    """Collect TaskManager log records for the duration of one test."""
    logger = logging.getLogger("agent.task_manager")
    collector = _LogCollector()
    logger.addHandler(collector)
    try:
        yield collector
    finally:
        logger.removeHandler(collector)


def _interrupted_task(settings, task_id: str) -> None:
    """直接落一条 INTERRUPTED 记录（resume 的入口条件），不跑任何图。"""
    now = datetime.now(timezone.utc).isoformat()
    Persistence(settings).save_task(
        Task(
            id=task_id,
            title=f"interrupted {task_id}",
            user_input="demo input",
            workspace=str(settings.artifacts_path),
            conversation=[ChatTurn(role="user", content="demo input")],
            status=TaskStatus.INTERRUPTED,
            created_at=now,
            updated_at=now,
        )
    )


def _wait_terminal(tm, task_id: str, timeout: float = 15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = tm.get_task(task_id)
        if task is not None and task.status.value in (
            "INTERRUPTED",
            "FAILED",
        ):
            return task
        time.sleep(0.05)
    return tm.get_task(task_id)


def _assert_resume_reports_degraded_checkpoint(tm) -> None:
    task_id = tm.create_task(title="resume probe", user_input="hello")
    assert _wait_terminal(tm, task_id).status == TaskStatus.INTERRUPTED
    with pytest.raises(RuntimeError, match="no checkpoint.*checkpointing is degraded"):
        tm.resume(task_id)


class TestPreMigrationStoreGuard:
    """旧格式快照：检测 → 告警 → 拒绝挂载（迁移 spec 用户故事 8）。"""

    def test_legacy_store_is_refused_with_actionable_error(self, tmp_path, tm_logs):
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        db = _write_legacy_store(settings.checkpoint_path / "checkpoints.sqlite")

        # 拒绝挂载 ≠ 拒绝启动：构造过程必须不抛。
        tm = make_manager(settings, MockLLMClient())

        assert tm.checkpoint_degraded_reason is not None
        assert "pre-migration" in tm.checkpoint_degraded_reason
        errors = tm_logs.messages(logging.ERROR)
        assert errors, "旧格式库必须被 ERROR 级告警，不能静默"
        assert any(str(db) in m for m in errors), errors
        # 提示文案要把人指向文档，而不是只说“坏了”。
        assert any("docs/migration-langgraph-1x.md" in m for m in errors), errors

    def test_resume_over_legacy_store_is_refused_as_no_checkpoint(self, tmp_path):
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        _write_legacy_store(settings.checkpoint_path / "checkpoints.sqlite")
        _interrupted_task(settings, "t-legacy")
        tm = make_manager(settings, MockLLMClient())

        # 拒绝挂载后走既有的「no checkpoint → 409」路径，闸门不被静默绕过。
        assert tm.checkpoint_degraded_reason is not None
        with pytest.raises(RuntimeError, match="no checkpoint.*checkpointing is degraded"):
            tm.resume("t-legacy")

    def test_new_tasks_run_one_round_with_refused_store_but_cannot_continue(
        self, tmp_path
    ):
        """拒绝挂载 = 第一轮照跑，但**所有**任务都不能续说，直到把库移走。

        Regression for the S5 review: the old claim「新任务不受影响」was false —
        without a checkpointer a brand-new task parks with nothing to continue
        from. Keep the behaviour and the wording in sync (see the startup log /
        `docs/migration-langgraph-1x.md` §2.4).
        """
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        db = _write_legacy_store(settings.checkpoint_path / "checkpoints.sqlite")
        _stamp(db, 1)  # the S4/v1 store this build refuses as `older`
        tm = make_manager(settings, MockLLMClient(final_answer="done anyway"))

        task_id = tm.create_task(title="fresh", user_input="hello")
        task = _wait_terminal(tm, task_id)

        assert task.status == TaskStatus.INTERRUPTED
        assert task.final_answer == "done anyway"
        assert tm.checkpoint_degraded_reason is not None
        assert "older build" in tm.checkpoint_degraded_reason
        with pytest.raises(RuntimeError, match="no checkpoint.*checkpointing is degraded"):
            tm.send_message(task_id, "one more")

    def test_empty_legacy_store_is_accepted(self, tmp_path):
        """0 行的旧库无可腐蚀数据，放行并能实际保存、恢复任务。"""
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        _write_legacy_store(settings.checkpoint_path / "checkpoints.sqlite", rows=0)

        tm = make_manager(settings, MockLLMClient(final_answer="empty store accepted"))
        assert tm.checkpoint_degraded_reason is None

        task_id = tm.create_task(title="empty store", user_input="hello")
        assert _wait_terminal(tm, task_id).status == TaskStatus.INTERRUPTED
        assert tm.resume(task_id) == {"ok": True, "status": TaskStatus.RUNNING.value}
        resumed = _wait_terminal(tm, task_id)
        assert resumed.status == TaskStatus.INTERRUPTED
        assert resumed.final_answer == "empty store accepted"

    def test_fresh_store_is_stamped_on_mount(self, tmp_path):
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        db = settings.checkpoint_path / "checkpoints.sqlite"
        assert not db.exists()

        make_manager(settings, MockLLMClient())

        assert _user_version(db) == CHECKPOINT_FORMAT_VERSION

    def test_store_stamped_by_a_newer_build_is_refused(self, tmp_path):
        """格式版本更高 = 更新的代码写的库，本 build 同样证明不了它。

        判据是 ``==`` 而不是 ``>=``：整个设计的立足点是「未证明即拒绝」，
        回滚之后自动信任未来版本会把这条哲学破掉。
        """
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        db = _write_legacy_store(settings.checkpoint_path / "checkpoints.sqlite")
        _stamp(db, CHECKPOINT_FORMAT_VERSION + 1)

        tm = make_manager(settings, MockLLMClient())

        assert tm.checkpoint_degraded_reason is not None
        assert "newer build" in tm.checkpoint_degraded_reason
        assert _user_version(db) == CHECKPOINT_FORMAT_VERSION + 1, "被拒的库不该被改写"
        _assert_resume_reports_degraded_checkpoint(tm)

    def test_store_stamped_by_an_older_build_is_refused(self, tmp_path):
        """#139 起，「旧 build 打的标」也是另一个图：planner/executor → agent。

        v1 的任务停在 END 时看起来还能读，但「换个图接着跑同一段 pregel 调度」
        从未被证明过；按本仓库的格式判据，拒绝挂载比赌一把更诚实。
        """
        older = CHECKPOINT_FORMAT_VERSION - 1
        assert older >= 1, "the older-format guard needs a previous stamped format"
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        db = _write_legacy_store(settings.checkpoint_path / "checkpoints.sqlite")
        _stamp(db, older)

        tm = make_manager(settings, MockLLMClient())

        assert tm.checkpoint_degraded_reason is not None
        assert "older build" in tm.checkpoint_degraded_reason
        assert _user_version(db) == older, "被拒的库不该被改写"
        _assert_resume_reports_degraded_checkpoint(tm)

    def test_own_writes_are_not_mistaken_for_legacy_on_restart(self, tmp_path, tm_logs):
        """假阳性会直接废掉 P3：本版本写的库，重启后必须仍被接受。"""
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        tm1 = make_manager(settings, MockLLMClient(final_answer="first era"))
        task_id = tm1.create_task(title="ckpt", user_input="hello")
        assert _wait_terminal(tm1, task_id).status == TaskStatus.INTERRUPTED
        tm1.shutdown()

        db = settings.checkpoint_path / "checkpoints.sqlite"
        assert _user_version(db) == CHECKPOINT_FORMAT_VERSION

        tm2 = make_manager(settings, MockLLMClient())

        assert tm2.checkpoint_degraded_reason is None
        assert not [m for m in tm_logs.messages(logging.ERROR) if str(db) in m]
        assert tm2.resume(task_id) == {"ok": True, "status": TaskStatus.RUNNING.value}
        resumed = _wait_terminal(tm2, task_id)
        assert resumed.status == TaskStatus.INTERRUPTED
        assert resumed.final_answer == "Task finished (mock)."


# ── Issue #7：durability="sync"（本次迁移显式采用的 1.x 新特性）───────────


class _StoreProbeTool(BaseTool):
    """在 tool 节点里像 crash-rescue 进程那样直接读 checkpoint 库。

    不复用 TaskManager 的连接，而是自己开一个：这就是“另一个进程能不能接着
    跑”的真实读法。读到的东西存在 ``observed`` 里给测试断言。
    """

    name = "store_probe"
    description = "probe the checkpoint store from inside a running graph"
    args_schema: Dict[str, Any] = {"type": "object", "properties": {}}

    def __init__(self, db_path: Path) -> None:
        super().__init__(None)
        self.db_path = db_path
        self.observed: Dict[str, Any] = {}

    def run(self, **kwargs: Any) -> ToolResult:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        try:
            threads = [
                r[0] for r in conn.execute("SELECT DISTINCT thread_id FROM checkpoints")
            ]
            latest: Dict[str, Any] = {}
            saver = SqliteSaver(conn)
            for tid in threads:
                tup = saver.get_tuple({"configurable": {"thread_id": tid}})
                if tup is not None:
                    latest = (tup.checkpoint or {}).get("channel_values", {}) or {}
            self.observed = {
                "threads": threads,
                "last_action": latest.get("_last_action"),
                "pending_tool_calls": list(latest.get("_current_tool_calls") or []),
            }
        finally:
            conn.close()
        return ToolResult(success=True, data=dict(self.observed))


class TestDurabilitySync:
    """``durability="sync"`` 是 resume 契约的地基。

    实测（每种模式 12 次重复，详见 docs/migration-langgraph-1x.md §5）：
    ``sync`` → 后一个 superstep 12/12 读得到前一个 superstep 的快照；
    ``async``（= 1.x 默认）→ 0/12；``exit`` → 0/12（运行中一行都不写）。
    两个方向都是确定的，所以下面两条断言不是 flaky：把 task_manager 的
    ``_DURABILITY`` 改回默认值，它们必红。
    """

    def test_sync_makes_the_previous_superstep_durable(self, tmp_path):
        """框架层保证：sync 下上一个 superstep 的写入已落盘。"""
        from langgraph.graph import END, START, StateGraph

        conn = sqlite3.connect(str(tmp_path / "dur.sqlite"), check_same_thread=False)
        saver = SqliteSaver(conn)
        cfg = _config("t-dur")
        seen: Dict[str, Any] = {}

        class _S(AgentState):
            pass

        def first(state: AgentState) -> dict:
            return {"_last_action": "tool_call"}

        def second(state: AgentState) -> dict:
            tup = saver.get_tuple(cfg)
            vals = (tup.checkpoint or {}).get("channel_values", {}) if tup else {}
            seen["durable"] = vals.get("_last_action") == "tool_call"
            return {}

        g = StateGraph(_S)
        g.add_node("first", first)
        g.add_node("second", second)
        g.add_edge(START, "first")
        g.add_edge("first", "second")
        g.add_edge("second", END)
        app = g.compile(checkpointer=saver)

        app.invoke({"task_id": "t-dur"}, cfg, durability="sync")
        conn.close()

        assert seen.get("durable") is True

    def test_run_path_persists_the_executor_write_before_the_tool_node(self, tmp_path):
        """生产路径（TaskManager.run）确实要了 sync。

        探针工具在 tool 节点里读库，断言 executor 那个 superstep 的写入
        （``_last_action`` / ``_current_tool_calls``）已经在磁盘上——这正是
        stop() 之后另一个进程能不能续跑的前提。
        """
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        probe = _StoreProbeTool(settings.checkpoint_path / "checkpoints.sqlite")
        mock = MockLLMClient(
            plan=["probe the store"],
            tool_calls=[{"id": "c1", "name": "store_probe", "arguments": {}}],
            final_answer="probed",
        )
        tm = TaskManager(
            settings,
            EventBus(),
            Persistence(settings),
            llm_client=mock,
            tools=[probe],
            model_store=ModelStore(settings, home_dir=settings.data_path / "home"),
        )
        try:
            task_id = tm.create_task(title="probe", user_input="hello")
            task = _wait_terminal(tm, task_id)
        finally:
            tm.shutdown()

        assert task.status == TaskStatus.INTERRUPTED, task.error
        assert probe.observed.get("threads"), "tool 节点执行时库里应已有本任务的 thread"
        assert probe.observed.get("last_action") == "tool_call", probe.observed
        calls = probe.observed.get("pending_tool_calls") or []
        assert calls and calls[0].get("tool_name") == "store_probe", probe.observed


class TestUnusableStoreDegradesGracefully:
    """拒绝挂载必须永远是「降级」，不能变成「起不来」或「误诊」。

    迁移前的构造函数不写盘（只有 connect + SqliteSaver），所以一个坏库只会
    让单个任务在 run() 的 try/except 里失败；迁移引入了打标写入与格式检测，
    两条新路径都必须保住“服务照常起”这个上界。
    """

    def test_corrupt_store_is_refused_without_crashing_startup(self, tmp_path, tm_logs):
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        db = settings.checkpoint_path / "checkpoints.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_bytes(b"this is not a sqlite database at all")

        tm = make_manager(settings, MockLLMClient(final_answer="still fine"))

        assert tm.checkpoint_degraded_reason is not None
        assert "unreadable" in tm.checkpoint_degraded_reason
        errors = tm_logs.messages(logging.ERROR)
        assert any("unreadable" in m and str(db) in m for m in errors), errors
        # 误诊守卫：这不是迁移遗留，不能叫人把快照移走了事（那既修不好根因，
        # 又白白丢掉历史快照）。
        assert not any("void by design" in m for m in errors), errors

        task_id = tm.create_task(title="t", user_input="hello")
        assert _wait_terminal(tm, task_id).status == TaskStatus.INTERRUPTED
        _assert_resume_reports_degraded_checkpoint(tm)

    def test_unwritable_store_degrades_to_no_checkpoint(self, tmp_path, tm_logs):
        """打不了标就不能挂载，但异常绝不能逃到 FastAPI lifespan 里。

        只读目录 / 属主不一致的容器挂载 / 磁盘满 / 陈旧锁 都会落到这条路径。
        """
        settings = make_settings(tmp_path, checkpoint_enabled=True)
        db = settings.checkpoint_path / "checkpoints.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        sqlite3.connect(str(db)).close()  # 空库：本来会被放行并打标
        os.chmod(db, 0o444)
        try:
            probe = sqlite3.connect(str(db))
            try:
                probe.execute("PRAGMA user_version = 1")
                writable = True
            except sqlite3.OperationalError:
                writable = False
            finally:
                probe.close()
            if writable:
                pytest.skip("平台忽略只读位（root / 容器挂载），无法复现该场景")

            tm = make_manager(settings, MockLLMClient(final_answer="still fine"))

            assert tm.checkpoint_degraded_reason is not None
            assert "not writable" in tm.checkpoint_degraded_reason
            errors = tm_logs.messages(logging.ERROR)
            assert any("not writable" in m and str(db) in m for m in errors), errors

            task_id = tm.create_task(title="t", user_input="hello")
            assert _wait_terminal(tm, task_id).status == TaskStatus.INTERRUPTED
            _assert_resume_reports_degraded_checkpoint(tm)
        finally:
            os.chmod(db, 0o666)  # 让 pytest 清理 tmp_path 时删得掉
