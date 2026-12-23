"""Orphan-task reconciliation on TaskManager startup (spec Issue #4, D5).

A crash leaves tasks stuck in RUNNING (or PENDING, before the worker thread
flipped the state) in ``tasks.json`` even though their execution threads are
gone. On construction, TaskManager must reconcile such orphans into
INTERRUPTED (the resumable state) exactly once, never rewrite an already
terminal status, and settle every step/tool call the dead process left in
flight — including on records an older startup flipped to INTERRUPTED without
touching their steps.

Also pins the persistence durability contract the resume feature rests on:
a torn ``tasks.json`` must never silently wipe task history.
"""

from __future__ import annotations

from datetime import datetime, timezone

from backend.api.schemas import ChatTurn, StepRecord, Task, TaskStatus, ToolCallRecord
from backend.core.llm.client import MockLLMClient
from backend.services.persistence import Persistence
from backend.tests.conftest import assert_no_in_flight, make_manager, make_settings


def _make_task_record(settings, task_id: str, status: str):
    """Write a raw task record into persistence without going through run()."""
    now = datetime.now(timezone.utc).isoformat()
    persistence = Persistence(settings)
    task = Task(
        id=task_id,
        title=f"orphan {task_id}",
        user_input="demo input",
        workspace=str(settings.artifacts_path),
        conversation=[ChatTurn(role="user", content="demo input")],
        status=TaskStatus(status),
        created_at=now,
        updated_at=now,
    )
    persistence.save_task(task)


class TestOrphanReconciliation:
    def test_orphan_running_task_becomes_interrupted_on_startup(self, tmp_path):
        settings = make_settings(tmp_path)
        _make_task_record(settings, "t-orphan", "RUNNING")

        # Rebuild the manager: the fresh process owns no live threads.
        rebuilt = make_manager(settings, MockLLMClient())
        task = rebuilt.get_task("t-orphan")
        assert task is not None
        assert task.status == TaskStatus.INTERRUPTED

    def test_orphan_pending_task_becomes_interrupted_on_startup(self, tmp_path):
        """Crash window between create_task() persist and thread start leaves
        PENDING records; they are equally dead and must be reconciled."""
        settings = make_settings(tmp_path)
        _make_task_record(settings, "t-pending", "PENDING")

        rebuilt = make_manager(settings, MockLLMClient())
        task = rebuilt.get_task("t-pending")
        assert task is not None
        assert task.status == TaskStatus.INTERRUPTED

    def test_orphan_reconcile_clears_stale_round_stop_reason_only_on_current_round(
        self, tmp_path
    ):
        """A pre-fix resume attempt can persist RUNNING with the old step_budget
        turn label still attached; startup reconciliation must land INTERRUPTED
        with unknown cause on this round while keeping earlier rounds intact."""
        settings = make_settings(tmp_path)
        now = datetime.now(timezone.utc).isoformat()
        persistence = Persistence(settings)
        persistence.save_task(
            Task(
                id="t-stale-label",
                title="orphan stale turn cause",
                user_input="second",
                workspace=str(settings.artifacts_path),
                status=TaskStatus.RUNNING,
                stop_reason="",
                created_at=now,
                updated_at=now,
                conversation=[
                    ChatTurn(
                        role="user", content="first", stop_reason="step_budget"
                    ),
                    ChatTurn(
                        role="assistant",
                        content="未完成：第一轮收尾",
                        stop_reason="step_budget",
                    ),
                    ChatTurn(
                        role="user", content="second", stop_reason="step_budget"
                    ),
                    ChatTurn(
                        role="assistant",
                        content="未完成：残留收尾",
                        stop_reason="step_budget",
                    ),
                ],
            )
        )

        rebuilt = make_manager(settings, MockLLMClient())
        task = rebuilt.get_task("t-stale-label")
        assert task is not None
        assert task.status == TaskStatus.INTERRUPTED
        assert task.stop_reason == ""
        assert [turn.stop_reason for turn in task.conversation] == [
            "step_budget",
            "step_budget",
            "",
            "",
        ]
        assert_no_in_flight(task)

        disk = Persistence(settings).load_task("t-stale-label")
        assert disk is not None
        assert [turn.stop_reason for turn in disk.conversation] == [
            "step_budget",
            "step_budget",
            "",
            "",
        ]

    def test_running_step_and_pending_call_are_settled(self, tmp_path):
        """A hard kill leaves the last step `running` and its call `pending`;
        the dead process can no longer run `finish()`, so startup settles them.
        A parked task must not keep a round labelled 执行中 forever."""
        settings = make_settings(tmp_path)
        now = datetime.now(timezone.utc).isoformat()
        persistence = Persistence(settings)
        persistence.save_task(
            Task(
                id="t-step",
                title="orphan with a running step",
                user_input="demo input",
                workspace=str(settings.artifacts_path),
                conversation=[ChatTurn(role="user", content="demo input")],
                status=TaskStatus.RUNNING,
                created_at=now,
                updated_at=now,
                steps=[
                    StepRecord(
                        index=1,
                        round=1,
                        status="done",
                        tool_calls=[
                            ToolCallRecord(id="c1", tool_name="ls", status="success")
                        ],
                    ),
                    StepRecord(
                        index=2,
                        round=1,
                        status="running",
                        tool_calls=[
                            ToolCallRecord(id="c2", tool_name="shell", status="pending")
                        ],
                    ),
                ],
            )
        )

        rebuilt = make_manager(settings, MockLLMClient())
        task = rebuilt.get_task("t-step")
        assert task is not None
        assert task.status == TaskStatus.INTERRUPTED
        assert task.steps[0].status == "done"
        assert task.steps[0].tool_calls[0].status == "success"
        assert task.steps[1].status == "failed"
        assert task.steps[1].tool_calls[0].status == "skipped"
        assert task.steps[1].tool_calls[0].error
        assert_no_in_flight(Persistence(settings).load_task("t-step"))

    def test_already_interrupted_record_is_still_settled(self, tmp_path):
        """An older startup flipped the status but kept the dead step running;
        the next startup heals it without rewriting the parked status."""
        settings = make_settings(tmp_path)
        now = datetime.now(timezone.utc).isoformat()
        Persistence(settings).save_task(
            Task(
                id="t-legacy",
                title="parked with a leftover running step",
                user_input="demo input",
                workspace=str(settings.artifacts_path),
                conversation=[ChatTurn(role="user", content="demo input")],
                status=TaskStatus.INTERRUPTED,
                created_at=now,
                updated_at=now,
                steps=[
                    StepRecord(
                        index=1,
                        round=1,
                        status="running",
                        tool_calls=[
                            ToolCallRecord(id="c1", tool_name="shell", status="pending")
                        ],
                    )
                ],
            )
        )

        rebuilt = make_manager(settings, MockLLMClient())
        task = rebuilt.get_task("t-legacy")
        assert task is not None
        assert task.status == TaskStatus.INTERRUPTED
        assert task.steps[0].status == "failed"
        assert task.steps[0].tool_calls[0].status == "skipped"
        # Persisted, not just fixed in memory.
        persisted = Persistence(settings).load_task("t-legacy")
        assert persisted is not None
        assert persisted.steps[0].status == "failed"
        assert_no_in_flight(persisted)

    def test_terminal_statuses_are_untouched(self, tmp_path):
        settings = make_settings(tmp_path)
        for tid, status in [
            ("t-done", "INTERRUPTED"),
            ("t-fail", "FAILED"),
            ("t-int", "INTERRUPTED"),
        ]:
            _make_task_record(settings, tid, status)

        rebuilt = make_manager(settings, MockLLMClient())
        assert rebuilt.get_task("t-done").status == TaskStatus.INTERRUPTED
        assert rebuilt.get_task("t-fail").status == TaskStatus.FAILED
        assert rebuilt.get_task("t-int").status == TaskStatus.INTERRUPTED

    def test_clean_startup_writes_nothing(self, tmp_path, monkeypatch):
        settings = make_settings(tmp_path)
        _make_task_record(settings, "t-clean", "INTERRUPTED")
        dumps: list[object] = []
        real_dump = Persistence._dump

        def counting_dump(self, overrides=None):
            dumps.append(overrides)
            return real_dump(self, overrides)

        monkeypatch.setattr(Persistence, "_dump", counting_dump)
        rebuilt = make_manager(settings, MockLLMClient())

        assert dumps == []
        assert rebuilt.get_task("t-clean").status == TaskStatus.INTERRUPTED

    def test_many_orphans_are_reconciled_with_one_write(self, tmp_path, monkeypatch):
        settings = make_settings(tmp_path)
        for i in range(5):
            _make_task_record(settings, f"t-orphan-{i}", "RUNNING")
        dumps: list[object] = []
        real_dump = Persistence._dump

        def counting_dump(self, overrides=None):
            dumps.append(overrides)
            return real_dump(self, overrides)

        monkeypatch.setattr(Persistence, "_dump", counting_dump)
        rebuilt = make_manager(settings, MockLLMClient())

        assert len(dumps) == 1
        assert isinstance(dumps[0], dict) and len(dumps[0]) == 5
        for i in range(5):
            assert rebuilt.get_task(f"t-orphan-{i}").status == TaskStatus.INTERRUPTED
        for i in range(5):
            assert Persistence(settings).load_task(f"t-orphan-{i}").status == TaskStatus.INTERRUPTED

    def test_failed_batch_leaves_memory_and_disk_live(self, tmp_path, monkeypatch):
        settings = make_settings(tmp_path)
        for i in range(3):
            _make_task_record(settings, f"t-live-{i}", "RUNNING")
        monkeypatch.setattr(Persistence, "_dump", lambda self, overrides=None: False)
        rebuilt = make_manager(settings, MockLLMClient())

        for i in range(3):
            assert rebuilt.get_task(f"t-live-{i}").status == TaskStatus.RUNNING
            assert (
                Persistence(settings).load_task(f"t-live-{i}").status
                == TaskStatus.RUNNING
            )


class TestTerminalRecordSettlement:
    def test_finalize_never_repersists_a_stale_running_step(self, tmp_path):
        """resume() restores checkpoint steps verbatim and finish() settles
        only the current round's last step, so finalize must settle the dead
        round's leftover or the next resume brings 「执行中」 back."""
        settings = make_settings(tmp_path)
        manager = make_manager(settings, MockLLMClient())
        now = datetime.now(timezone.utc).isoformat()
        task = Task(
            id="t-resumed",
            title="resumed after a hard kill",
            user_input="demo input",
            workspace=str(settings.artifacts_path),
            conversation=[ChatTurn(role="user", content="demo input")],
            status=TaskStatus.RUNNING,
            created_at=now,
            updated_at=now,
        )

        manager._finalize_terminal(
            task,
            {
                "status": "INTERRUPTED",
                "steps": [
                    {
                        "index": 2,
                        "round": 1,
                        "thought": "Step 2: acting.",
                        "reasoning": "",
                        "status": "running",
                        "tool_calls": [
                            {
                                "id": "c2",
                                "tool_name": "shell",
                                "input": {},
                                "output": None,
                                "status": "pending",
                                "error": None,
                            }
                        ],
                    }
                ],
                "messages": [],
                "final_answer": "",
            },
        )

        assert task.status == TaskStatus.INTERRUPTED
        assert task.steps[0].status == "failed"
        assert task.steps[0].tool_calls[0].status == "skipped"
        assert task.steps[0].tool_calls[0].error
        persisted = Persistence(settings).load_task("t-resumed")
        assert persisted is not None
        assert persisted.steps[0].status == "failed"
        assert_no_in_flight(persisted)

    def test_finalize_writes_the_record_once(self, tmp_path, monkeypatch):
        settings = make_settings(tmp_path)
        manager = make_manager(settings, MockLLMClient())
        now = datetime.now(timezone.utc).isoformat()
        task = Task(
            id="t-finalize-batch",
            title="finalize batch",
            user_input="demo input",
            workspace=str(settings.artifacts_path),
            conversation=[ChatTurn(role="user", content="demo input")],
            status=TaskStatus.RUNNING,
            created_at=now,
            updated_at=now,
        )
        assert manager.persistence.save_task(task)
        dumps: list[object] = []
        real_dump = manager.persistence._dump

        def counting_dump(overrides=None):
            dumps.append(overrides)
            return real_dump(overrides)

        monkeypatch.setattr(manager.persistence, "_dump", counting_dump)
        manager._finalize_terminal(
            task,
            {
                "status": "INTERRUPTED",
                "steps": [
                    {
                        "index": 1,
                        "round": 1,
                        "thought": "Step 1: acting.",
                        "reasoning": "",
                        "status": "running",
                        "tool_calls": [
                            {
                                "id": "c1",
                                "tool_name": "shell",
                                "input": {},
                                "output": None,
                                "status": "pending",
                                "error": None,
                            }
                        ],
                    }
                ],
                "messages": [],
                "final_answer": "",
            },
        )

        assert len(dumps) == 1
        assert task.status == TaskStatus.INTERRUPTED
        assert task.steps[0].status == "failed"
        persisted = Persistence(settings).load_task("t-finalize-batch")
        assert persisted is not None
        assert persisted.steps[0].status == "failed"
        assert_no_in_flight(persisted)

    def test_failed_finalize_write_keeps_memory_and_disk_unchanged(
        self, tmp_path, monkeypatch
    ):
        settings = make_settings(tmp_path)
        manager = make_manager(settings, MockLLMClient())
        now = datetime.now(timezone.utc).isoformat()
        task = Task(
            id="t-finalize-fail",
            title="finalize failure",
            user_input="demo input",
            workspace=str(settings.artifacts_path),
            conversation=[ChatTurn(role="user", content="demo input")],
            status=TaskStatus.RUNNING,
            created_at=now,
            updated_at=now,
        )
        assert manager.persistence.save_task(task)
        before_updated = task.updated_at
        monkeypatch.setattr(
            manager.persistence, "_dump", lambda overrides=None: False
        )

        manager._finalize_terminal(
            task,
            {
                "status": "INTERRUPTED",
                "steps": [
                    {
                        "index": 1,
                        "round": 1,
                        "thought": "Step 1: acting.",
                        "reasoning": "",
                        "status": "running",
                        "tool_calls": [],
                    }
                ],
                "messages": [],
                "final_answer": "lost",
            },
        )

        assert task.status == TaskStatus.RUNNING
        assert task.steps == []
        assert task.final_answer == ""
        assert task.updated_at == before_updated
        persisted = Persistence(settings).load_task("t-finalize-fail")
        assert persisted is not None
        assert persisted.status == TaskStatus.RUNNING
        assert persisted.steps == []

    def test_failed_record_with_in_flight_step_is_settled(self, tmp_path):
        """The sweep is status-agnostic about the leftovers: a FAILED record
        can also carry a step the crash cut down mid-flight."""
        settings = make_settings(tmp_path)
        now = datetime.now(timezone.utc).isoformat()
        Persistence(settings).save_task(
            Task(
                id="t-failed-leftover",
                title="failed with a running step",
                user_input="demo input",
                workspace=str(settings.artifacts_path),
                conversation=[ChatTurn(role="user", content="demo input")],
                status=TaskStatus.FAILED,
                created_at=now,
                updated_at=now,
                steps=[
                    StepRecord(
                        index=1,
                        round=1,
                        status="running",
                        tool_calls=[
                            ToolCallRecord(id="c1", tool_name="shell", status="pending")
                        ],
                    )
                ],
            )
        )

        rebuilt = make_manager(settings, MockLLMClient())
        task = rebuilt.get_task("t-failed-leftover")
        assert task is not None
        assert task.status == TaskStatus.FAILED
        assert task.steps[0].status == "failed"
        assert task.steps[0].tool_calls[0].status == "skipped"
        assert_no_in_flight(Persistence(settings).load_task("t-failed-leftover"))


class TestPersistenceDurability:
    """The disk contract under review finding #2: a torn write must never
    erase history, and concurrent saves must not corrupt the dump."""

    def test_corrupt_tasks_file_is_preserved_and_start_fresh(self, tmp_path):
        settings = make_settings(tmp_path)
        _make_task_record(settings, "t-keep", "INTERRUPTED")

        # Corrupt the file the way a torn write would.
        tasks_file = settings.data_path / "tasks.json"
        tasks_file.write_text('{"id": "t-keep"', encoding="utf-8")

        fresh = Persistence(settings)
        assert fresh.load_task("t-keep") is None  # starts clean...
        # ...but the corrupted original is kept for forensics, not deleted.
        backups = list(settings.data_path.glob("tasks.json.corrupt-*"))
        assert backups, "corrupt tasks.json was silently destroyed"

    def test_concurrent_saves_keep_all_records(self, tmp_path):
        import threading

        settings = make_settings(tmp_path)
        persistence = Persistence(settings)
        errors: list[Exception] = []

        def save(i: int) -> None:
            try:
                for j in range(20):
                    now = datetime.now(timezone.utc).isoformat()
                    t = Task(
                        id=f"t-{i}-{j}",
                        title="conc",
                        user_input="conc",
                        workspace=str(settings.artifacts_path),
                        conversation=[ChatTurn(role="user", content="conc")],
                        status=TaskStatus.INTERRUPTED,
                        created_at=now,
                        updated_at=now,
                    )
                    persistence.save_task(t)
            except Exception as exc:  # pragma: no cover - diagnostic
                errors.append(exc)

        threads = [threading.Thread(target=save, args=(i,)) for i in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()

        assert not errors
        assert len(persistence.list_all()) == 160
        reread = Persistence(settings)
        assert len(reread.list_all()) == 160

    def test_list_all_returns_every_task(self, tmp_path):
        settings = make_settings(tmp_path)
        for i in range(60):
            _make_task_record(settings, f"t-{i}", "INTERRUPTED")
        persistence = Persistence(settings)
        assert len(persistence.list_tasks(limit=50)) == 50  # existing API unchanged
        assert len(persistence.list_all()) == 60
