"""Failure-path tests for #253 (persistence + lifecycle containment).

These pin the behaviours the HIGH/MEDIUM findings asked for without starting a
real model: a dump failure is visible, a bad checkpoint path degrades instead
of crashing startup, shutdown never closes sqlite under a live worker, and a
trace-file error cannot leave a RUNNING task with no worker.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.api.schemas import ChatTurn, Task, TaskStatus
from backend.core.llm.client import MockLLMClient
from backend.services import plan_file
from backend.services.persistence import Persistence, PersistenceError
from backend.tests.conftest import make_manager, make_settings


def _parked_task(settings, task_id: str = "t-parked") -> Task:
    now = datetime.now(timezone.utc).isoformat()
    persistence = Persistence(settings)
    task = Task(
        id=task_id,
        title="parked",
        user_input="hi",
        workspace=str(settings.artifacts_path),
        status=TaskStatus.INTERRUPTED,
        conversation=[ChatTurn(role="user", content="hi")],
        created_at=now,
        updated_at=now,
    )
    assert persistence.save_task(task)
    return task


def _allow_resume(tm, monkeypatch) -> None:
    monkeypatch.setattr(tm, "_has_checkpoint", lambda task_id: True)


def _trace_denied(*args, **kwargs):
    raise OSError("trace directory denied")


class _AliveThread:
    def __init__(self) -> None:
        self._release = threading.Event()

    def is_alive(self) -> bool:
        return not self._release.is_set()

    def join(self, timeout=None) -> None:
        pass

    def finish(self) -> None:
        self._release.set()


class _Conn:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_create_task_save_failure_aborts_without_worker(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient())
    monkeypatch.setattr(tm.persistence, "save_task", lambda task: False)

    with pytest.raises(PersistenceError):
        tm.create_task(title="x", user_input="hello")

    assert tm.list_tasks() == []
    assert tm.wait_for_idle(timeout=0.01) is True
    assert not list(settings.trace_path.glob("*.jsonl"))


def test_checkpoint_dir_that_is_a_file_degrades(tmp_path):
    blocker = tmp_path / "checkpoint-file"
    blocker.write_text("not a directory", encoding="utf-8")
    settings = make_settings(
        tmp_path, checkpoint_enabled=True, checkpoint_dir=str(blocker)
    )

    tm = make_manager(settings, MockLLMClient())

    assert tm.checkpoint_degraded_reason is not None
    assert str(blocker) in tm.checkpoint_degraded_reason
    assert "do NOT delete snapshots" in tm.checkpoint_degraded_reason


def test_checkpoint_connect_failure_degrades(tmp_path, monkeypatch):
    real_connect = sqlite3.connect

    def fake_connect(*args, **kwargs):
        if kwargs.get("check_same_thread") is False:
            raise sqlite3.OperationalError("database is locked")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", fake_connect)
    settings = make_settings(tmp_path, checkpoint_enabled=True)

    tm = make_manager(settings, MockLLMClient())

    assert tm.checkpoint_degraded_reason is not None
    assert "could not be opened" in tm.checkpoint_degraded_reason


def test_resume_and_continue_report_the_checkpoint_degradation(tmp_path):
    """#253 AC2: the 409 quotes the startup cause, not a contradictory hint."""
    blocker = tmp_path / "checkpoint-file"
    blocker.write_text("not a directory", encoding="utf-8")
    settings = make_settings(
        tmp_path, checkpoint_enabled=True, checkpoint_dir=str(blocker)
    )
    _parked_task(settings)
    tm = make_manager(settings, MockLLMClient())

    with pytest.raises(RuntimeError, match="checkpointing is degraded"):
        tm.resume("t-parked")
    with pytest.raises(RuntimeError, match="checkpointing is degraded"):
        tm.send_message("t-parked", "next")


def test_resume_without_checkpoint_keeps_the_generic_remedy(tmp_path):
    settings = make_settings(tmp_path)  # checkpointing switched off
    _parked_task(settings)
    tm = make_manager(settings, MockLLMClient())

    with pytest.raises(RuntimeError, match="checkpoints disabled"):
        tm.resume("t-parked")
    assert tm.checkpoint_degraded_reason is None


def test_shutdown_keeps_connection_and_clears_secrets_while_worker_is_alive(tmp_path):
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    conn = _Conn()
    worker = _AliveThread()
    tm._checkpoint_conn = conn
    tm._threads["t-live"] = worker
    tm._known_secrets.add("sk-live")
    assert tm.redact("prefix sk-live suffix") == "prefix [redacted] suffix"

    assert tm.shutdown() is False

    assert conn.closed is False
    assert tm.wait_for_idle(timeout=0.01) is False
    # Credential hygiene must not be skipped by the early return.
    assert tm.redact("prefix sk-live suffix") == "prefix sk-live suffix"

    worker.finish()
    assert tm.wait_for_idle(timeout=1.0) is True
    assert tm.shutdown() is True
    assert conn.closed is True


def test_wait_for_idle_returns_true_with_no_workers(tmp_path):
    tm = make_manager(make_settings(tmp_path), MockLLMClient())

    assert tm.wait_for_idle(0.01) is True


def test_wait_for_idle_returns_false_when_a_worker_outlives_the_timeout(tmp_path):
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    tm._threads["t-live"] = _AliveThread()

    assert tm.wait_for_idle(0.01) is False


def test_wait_for_idle_waits_for_a_finishing_worker(tmp_path):
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    thread = threading.Thread(target=lambda: None)
    thread.start()
    tm._threads["t-finishing"] = thread

    assert tm.wait_for_idle(5.0) is True
    assert not thread.is_alive()


def test_shutdown_returns_true_when_resources_are_released(tmp_path):
    tm = make_manager(make_settings(tmp_path, checkpoint_enabled=True), MockLLMClient())

    assert tm.shutdown() is True


def test_shutdown_returns_true_on_a_repeat_after_a_clean_release(tmp_path):
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    assert tm.shutdown() is True

    assert tm.shutdown() is True


def test_shutdown_returns_false_when_a_worker_outlives_the_join(tmp_path):
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    tm._threads["t-live"] = _AliveThread()

    assert tm.shutdown() is False
    assert tm.wait_for_idle(timeout=0.01) is False


def test_shutdown_returns_false_when_a_step_fails(tmp_path):
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    tm._mcp = _BoomMcp()

    assert tm.shutdown() is False


def test_shutdown_clears_registered_secrets_without_a_checkpoint_connection(tmp_path):
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    tm._known_secrets.add("sk-idle")
    assert tm.redact("prefix sk-idle suffix") == "prefix [redacted] suffix"

    assert tm.shutdown() is True

    assert tm.redact("prefix sk-idle suffix") == "prefix sk-idle suffix"


def test_shutdown_closes_connection_when_idle(tmp_path):
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient())
    assert tm._checkpoint_conn is not None

    tm.shutdown()

    assert tm._checkpoint_conn is None


def test_shutdown_logs_each_step(tmp_path, caplog, app_log_capture):
    """#260 AC4: a normal shutdown is visible in the log, step by step.

    Before this, a clean shutdown logged nothing at all — an operator could
    not tell "resources were released" from "shutdown never ran".
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient())
    assert tm._checkpoint_conn is not None
    app_log_capture("task_manager")
    with caplog.at_level(logging.INFO):
        tm.shutdown()

    assert "shutdown: begin" in caplog.text
    assert "all worker threads joined" in caplog.text
    assert "shutdown: checkpoint connection close done" in caplog.text
    assert "shutdown: complete" in caplog.text


def test_shutdown_logs_the_incomplete_path(tmp_path, caplog, app_log_capture):
    """#260 AC4: a worker outliving the join is named in the log — and the
    idle path's "complete" line must not appear for it."""
    tm = make_manager(make_settings(tmp_path), MockLLMClient())
    tm._threads["t-live"] = _AliveThread()
    app_log_capture("task_manager")
    with caplog.at_level(logging.INFO):
        tm.shutdown()

    assert "still alive after 5s" in caplog.text
    assert "shutdown: complete" not in caplog.text


class _BoomMcp:
    def cleanup(self) -> None:
        raise RuntimeError("mcp boom")


class _BoomConn:
    def close(self) -> None:
        raise RuntimeError("close boom")


def test_shutdown_logs_failures_instead_of_success_lines(tmp_path, caplog, app_log_capture):
    """#260 rework (S3): a failed step must not be followed by its success line.

    Two contradictory lines ("cleanup failed" + "cleaned up") make the log
    unreadable exactly when the operator needs it; the final line must then be
    "finished with errors", not "complete".
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient())
    tm._mcp = _BoomMcp()
    tm._checkpoint_conn = _BoomConn()
    app_log_capture("task_manager")
    with caplog.at_level(logging.INFO):
        tm.shutdown()

    assert "shutdown: MCP cleanup failed" in caplog.text
    assert "mcp boom" in caplog.text
    assert "shutdown: MCP cleanup done" not in caplog.text
    assert "shutdown: checkpoint connection close failed" in caplog.text
    assert "close boom" in caplog.text
    assert "shutdown: checkpoint connection close done" not in caplog.text
    assert "shutdown: finished with errors" in caplog.text
    assert "shutdown: complete" not in caplog.text


def test_second_shutdown_says_already_complete(tmp_path, caplog, app_log_capture):
    """#260 rework (AC4): a repeat shutdown must not replay the sequence.

    Replaying "begin → … → complete" read as if resources had been released a
    second time; the flag makes the repeat an explicit no-op line instead.
    The alive path deliberately stays un-flagged so a later call can still
    finish the job (close the connection once the workers are gone).
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient())
    tm.shutdown()
    caplog.clear()  # only the REPEAT call's records are under test here
    app_log_capture("task_manager")
    with caplog.at_level(logging.INFO):
        tm.shutdown()

    assert "already complete" in caplog.text
    assert "shutdown: begin" not in caplog.text
    assert "checkpoint connection close done" not in caplog.text


def test_failed_shutdown_leaves_the_latch_open(tmp_path, caplog, app_log_capture):
    """#260 rework (LOW-4): a failed shutdown must not latch "already complete".

    A failed step is often transient (a locked store closes on the next try);
    latching on failure would turn every later call into a silent no-op that
    claims "already complete". The latch engages only after a clean release.
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient())
    app_log_capture("task_manager")
    with caplog.at_level(logging.INFO):
        tm._checkpoint_conn = _BoomConn()
        tm.shutdown()
        assert "finished with errors" in caplog.text
        assert "already complete" not in caplog.text

        caplog.clear()
        # The transient failure clears: the retry completes, and only now does
        # the latch engage.
        tm._checkpoint_conn = _Conn()
        tm.shutdown()
        assert "shutdown: complete" in caplog.text
        assert "already complete" not in caplog.text

        caplog.clear()
        tm.shutdown()
    assert "already complete" in caplog.text


def test_resume_trace_failure_leaves_task_interrupted(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    before = _parked_task(settings)
    tm = make_manager(settings, MockLLMClient())
    _allow_resume(tm, monkeypatch)
    monkeypatch.setattr(tm._trace, "attach", _trace_denied)

    with pytest.raises(RuntimeError, match="trace is unavailable"):
        tm.resume("t-parked")

    task = tm.get_task("t-parked")
    assert task.status == TaskStatus.INTERRUPTED
    assert task.updated_at == before.updated_at
    assert tm.wait_for_idle(timeout=0.01) is True


def test_resume_save_failure_rolls_back_to_parked(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    _parked_task(settings)
    tm = make_manager(settings, MockLLMClient())
    _allow_resume(tm, monkeypatch)
    monkeypatch.setattr(tm.persistence, "save_task", lambda task: False)

    with pytest.raises(PersistenceError):
        tm.resume("t-parked")

    task = tm.get_task("t-parked")
    assert task.status == TaskStatus.INTERRUPTED
    assert tm.wait_for_idle(timeout=0.01) is True


def test_continue_trace_failure_keeps_turn_out(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    _parked_task(settings)
    tm = make_manager(settings, MockLLMClient())
    _allow_resume(tm, monkeypatch)
    monkeypatch.setattr(tm._trace, "attach", _trace_denied)

    with pytest.raises(RuntimeError, match="trace is unavailable"):
        tm.send_message("t-parked", "next")

    task = tm.get_task("t-parked")
    assert task.status == TaskStatus.INTERRUPTED
    assert [turn.content for turn in task.conversation] == ["hi"]
    assert tm.wait_for_idle(timeout=0.01) is True


def test_continue_save_failure_rolls_back_user_turn(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    _parked_task(settings)
    tm = make_manager(settings, MockLLMClient())
    _allow_resume(tm, monkeypatch)
    monkeypatch.setattr(tm.persistence, "save_task", lambda task: False)

    with pytest.raises(PersistenceError):
        tm.send_message("t-parked", "next")

    task = tm.get_task("t-parked")
    assert task.status == TaskStatus.INTERRUPTED
    assert [turn.content for turn in task.conversation] == ["hi"]
    assert tm.wait_for_idle(timeout=0.01) is True


def test_set_mode_save_failure_rolls_back(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    _parked_task(settings)
    tm = make_manager(settings, MockLLMClient())
    monkeypatch.setattr(tm.persistence, "save_task", lambda task: False)

    with pytest.raises(PersistenceError):
        tm.set_mode("t-parked", "plan")

    assert tm.get_task("t-parked").mode.value == "build"


def test_set_model_save_failure_rolls_back(tmp_path, monkeypatch):
    """#264: set_model now uses the same transactional seam as the other paths."""
    settings = make_settings(tmp_path)
    _parked_task(settings)
    tm = make_manager(settings, MockLLMClient())
    tm.models.add_provider(
        id="other", name="other", base_url="https://example.invalid/v1"
    )
    target = tm.models.add_model("other", model="other-model")
    monkeypatch.setattr(tm.persistence, "save_task", lambda task: False)

    with pytest.raises(PersistenceError):
        tm.set_model("t-parked", target.id)

    assert tm.get_task("t-parked").model == ""


def test_set_plan_save_failure_rolls_back_fields_and_file(tmp_path, monkeypatch):
    """#264: set_plan (missed by the ticket) is transactional on both stores."""
    settings = make_settings(tmp_path)
    _parked_task(settings)
    tm = make_manager(settings, MockLLMClient())
    assert tm.set_plan("t-parked", "old plan")["version"] == 1
    before = tm.get_task("t-parked")
    # F1: Persistence.load_task returns the live record (persistence.py:136-138),
    # so comparing two task objects is tautological — set_plan mutates that same
    # object. Capture scalars instead; this goes red if the field rollback in
    # _mutate_task is ever removed.
    before_version = before.plan_version
    before_hash = before.plan_hash
    before_updated_at = before.updated_at
    workspace = Path(before.workspace)
    monkeypatch.setattr(tm.persistence, "save_task", lambda task: False)

    with pytest.raises(PersistenceError):
        tm.set_plan("t-parked", "new plan")

    after = tm.get_task("t-parked")
    assert after.plan_version == before_version
    assert after.plan_hash == before_hash
    assert after.updated_at == before_updated_at
    assert plan_file.read_plan(workspace, "t-parked") == "old plan"


def test_stop_save_failure_rolls_back_status(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient())
    now = datetime.now(timezone.utc).isoformat()
    task = Task(
        id="t-running",
        title="running",
        user_input="hi",
        workspace=str(settings.artifacts_path),
        conversation=[ChatTurn(role="user", content="hi")],
        status=TaskStatus.RUNNING,
        created_at=now,
        updated_at=now,
    )
    assert tm.persistence.save_task(task)
    monkeypatch.setattr(tm.persistence, "save_task", lambda candidate: False)

    with pytest.raises(PersistenceError):
        tm.stop("t-running")

    assert tm.get_task("t-running").status == TaskStatus.RUNNING
    assert tm._stop_flags.get("t-running") is True


def test_create_api_surfaces_persistence_failure(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app

    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient())
    with TestClient(app, base_url="http://localhost") as client:
        client.app.state.settings = settings
        client.app.state.task_manager = tm
        client.app.state.persistence = tm.persistence
        monkeypatch.setattr(tm.persistence, "save_task", lambda task: False)

        response = client.post("/api/tasks", json={"input": "hello"})

    assert response.status_code == 500
    assert "could not persist" in response.json()["detail"]
