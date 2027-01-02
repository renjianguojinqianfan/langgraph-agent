"""C6: the plan is one Markdown file in the task workspace (ADR 0010 decision 4).

Covers the #153 regressions: an edited file is what the next round sends, the
plan message survives compression and appears exactly once, a deleted file
means no plan, and a model write to the file is picked up next call.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.core.llm.client import MockLLMClient
from backend.main import app
from backend.services import plan_file
from backend.tests.conftest import make_manager, make_settings


class _RecordingLLM(MockLLMClient):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.transcripts: list[list[dict]] = []

    def complete(self, messages, tools=None, **kwargs):
        self.transcripts.append([dict(m) for m in messages])
        return super().complete(messages, tools=tools, **kwargs)


def _wait(tm, task_id, timeout=20.0):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = tm.get_task(task_id)
        if task and task.status.value in ("INTERRUPTED", "FAILED"):
            return task
        time.sleep(0.05)
    raise AssertionError("task never parked")


def _plan_messages(transcript):
    return [
        m["content"]
        for m in transcript
        if m.get("role") == "user" and plan_file.is_plan_message(m.get("content"))
    ]


#: The one gray note is a protocol line, not a prefix (#236): keep the sampling
#: assertions exact so a model answer that merely starts with the same words is
#: never mistaken for it.
_PLAN_NOTE_RE = re.compile(r"^计划已更新到第 \d+ 版。$")


def _is_plan_note_text(content) -> bool:
    return bool(_PLAN_NOTE_RE.fullmatch(str(content or "").strip()))


def test_plan_mode_writes_the_file_and_git_ignores_it(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is required")
    settings = make_settings(tmp_path)
    workspace = settings.artifacts_path
    workspace.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=workspace, check=True, capture_output=True)
    tm = make_manager(settings, MockLLMClient(plan=["first step"], final_answer="ok"))

    task_id = tm.create_task("p", "plan it", mode="plan", workspace=str(workspace))
    task = _wait(tm, task_id)

    path = plan_file.plan_path(workspace, task_id)
    assert path.is_file()
    assert "first step" in path.read_text(encoding="utf-8")
    assert (workspace / ".qianfan" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert task.plan_version == 1
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=workspace, check=True, capture_output=True, text=True
    ).stdout
    assert ".qianfan" not in status


def test_a_non_plan_reply_does_not_create_the_file(tmp_path):
    class _QuestionLLM:
        def complete(self, messages, tools=None, **kwargs):
            from backend.core.llm.client import LLMResponse

            return LLMResponse(content="Which folder should I use?")

    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    _wait(tm, task_id)

    from backend.core.agent.nodes import AgentRuntime

    runtime = AgentRuntime(
        task_id,
        tm,
        llm=_QuestionLLM(),
        tools=[],
        tool_schemas=[],
    )
    state = {
        "task_id": task_id,
        "mode": "plan",
        "messages": [{"role": "user", "content": "hi"}],
        "plan_text": "",
        "plan_version": 0,
        "plan_hash": "",
        "steps": [],
        "status": "RUNNING",
        "stop_requested": False,
        "step_index": 0,
        "round_steps": 0,
        "final_answer": "",
        "error": "",
        "_last_action": "",
        "_current_tool_calls": [],
        "subtasks": [],
    }
    runtime.agent(state)

    assert state["final_answer"] == "Which folder should I use?"
    assert not plan_file.plan_path(Path(tm.get_task(task_id).workspace), task_id).exists()


def test_a_non_plan_reply_keeps_the_previous_plan_note(tmp_path):
    class _QuestionLLM:
        def complete(self, messages, tools=None, **kwargs):
            from backend.core.llm.client import LLMResponse

            return LLMResponse(content="Which folder should I use?")

    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    _wait(tm, task_id)
    workspace = Path(tm.get_task(task_id).workspace)
    text = "# Plan\n\n1. existing"
    plan_file.write_plan(workspace, task_id, text)

    from backend.core.agent.nodes import AgentRuntime

    runtime = AgentRuntime(
        task_id,
        tm,
        llm=_QuestionLLM(),
        tools=[],
        tool_schemas=[],
    )
    state = {
        "task_id": task_id,
        "mode": "plan",
        "messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "计划已更新到第 1 版。"},
        ],
        "plan_text": text,
        "plan_version": 1,
        "plan_hash": plan_file.plan_hash(text),
        "steps": [],
        "status": "RUNNING",
        "stop_requested": False,
        "step_index": 0,
        "round_steps": 0,
        "final_answer": "",
        "error": "",
        "_last_action": "",
        "_current_tool_calls": [],
        "subtasks": [],
    }
    runtime.agent(state)

    notes = [
        m
        for m in state["messages"]
        if m.get("role") == "assistant"
        and _is_plan_note_text(m.get("content"))
    ]
    assert len(notes) == 1
    assert notes[0]["content"] == "计划已更新到第 1 版。"
    assert state["messages"][-1]["content"] == "Which folder should I use?"


def test_edited_file_is_what_the_next_round_sends(tmp_path):
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    llm = _RecordingLLM(final_answer="done")
    tm = make_manager(settings, llm)
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    task = _wait(tm, task_id)
    workspace = Path(task.workspace)

    plan_file.write_plan(workspace, task_id, "# Plan\n\n1. edited externally")
    llm.transcripts.clear()
    tm.send_message(task_id, "go")
    _wait(tm, task_id)

    texts = _plan_messages(llm.transcripts[0])
    assert len(texts) == 1
    assert "edited externally" in texts[0]
    assert tm.get_task(task_id).plan_version == 1
    conversation = tm.get_task(task_id).conversation
    notes = [
        t
        for t in conversation
        if t.role == "assistant" and _is_plan_note_text(t.content)
    ]
    assert len(notes) == 1
    assert "第 1 版" in notes[0].content


def test_exactly_one_plan_message_even_after_compression(tmp_path):
    settings = make_settings(
        tmp_path,
        checkpoint_enabled=True,
        context_token_budget=1,
        context_keep_recent=1,
    )
    llm = _RecordingLLM(final_answer="done")
    tm = make_manager(settings, llm)
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    task = _wait(tm, task_id)
    workspace = Path(task.workspace)
    plan_file.write_plan(workspace, task_id, "# Plan\n\n1. keep me")

    llm.transcripts.clear()
    tm.send_message(task_id, "go")
    _wait(tm, task_id)

    assert llm.transcripts
    for transcript in llm.transcripts:
        texts = _plan_messages(transcript)
        assert len(texts) == 1
        assert "keep me" in texts[0]


def test_compression_replaces_an_old_plan_message_with_the_latest(tmp_path):
    settings = make_settings(tmp_path, context_token_budget=1, context_keep_recent=1)
    llm = _RecordingLLM(final_answer="done")
    tm = make_manager(settings, llm)
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    task = _wait(tm, task_id)
    workspace = Path(task.workspace)
    plan_file.write_plan(workspace, task_id, "# Plan\n\n1. latest")

    from backend.core.agent.nodes import AgentRuntime

    runtime = AgentRuntime(task_id, tm, llm=llm, tools=[], tool_schemas=[])
    state = {
        "task_id": task_id,
        "mode": "build",
        "messages": [
            {"role": "user", "content": plan_file.render_plan_message("# Plan\n\n1. stale")},
            *[{"role": "user", "content": "x" * 2000} for _ in range(3)],
            {"role": "assistant", "content": "y" * 2000},
        ],
        "plan_text": "",
        "plan_version": 1,
        "plan_hash": plan_file.plan_hash("# Plan\n\n1. stale"),
        "steps": [],
        "status": "RUNNING",
        "stop_requested": False,
        "step_index": 0,
        "round_steps": 0,
        "final_answer": "",
        "error": "",
        "_last_action": "",
        "_current_tool_calls": [],
        "subtasks": [],
    }
    built = runtime._build_messages(state, "system")
    plans = [m for m in built if plan_file.is_plan_message(m.get("content"))]
    assert len(plans) == 1
    assert "latest" in plans[0]["content"]
    assert "stale" not in plans[0]["content"]


def test_compression_refreshes_a_mid_round_plan(tmp_path):
    settings = make_settings(tmp_path, context_token_budget=1, context_keep_recent=1)
    llm = _RecordingLLM(final_answer="done")
    tm = make_manager(settings, llm)
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    task = _wait(tm, task_id)
    workspace = Path(task.workspace)
    first = "# Plan\n\n1. first"
    plan_file.write_plan(workspace, task_id, first)
    plan_file.write_plan(workspace, task_id, "# Plan\n\n1. second")

    from backend.core.agent.nodes import AgentRuntime

    runtime = AgentRuntime(task_id, tm, llm=llm, tools=[], tool_schemas=[])
    state = {
        "task_id": task_id,
        "mode": "build",
        "messages": [
            {"role": "user", "content": plan_file.render_plan_message(first)},
            *[{"role": "user", "content": "x" * 2000} for _ in range(3)],
            {"role": "assistant", "content": "y" * 2000},
        ],
        "plan_text": first,
        "plan_version": 1,
        "plan_hash": plan_file.plan_hash(first),
        "steps": [],
        "status": "RUNNING",
        "stop_requested": False,
        "step_index": 0,
        "round_steps": 5,  # mid-round: only compression may refresh the file
        "final_answer": "",
        "error": "",
        "_last_action": "",
        "_current_tool_calls": [],
        "subtasks": [],
    }
    built = runtime._build_messages(state, "system")

    plans = [m for m in built if plan_file.is_plan_message(m.get("content"))]
    assert len(plans) == 1
    assert "second" in plans[0]["content"]
    assert state["plan_version"] == 2
    notes = [
        m
        for m in built
        if m.get("role") == "assistant"
        and _is_plan_note_text(m.get("content"))
    ]
    assert len(notes) == 1
    assert "第 2 版" in notes[0]["content"]


def test_a_user_message_that_merely_starts_with_the_prefix_is_kept(tmp_path):
    messages = [{"role": "user", "content": "[qianfan-plan] I typed this"}]
    plan_file.sync_plan_message(messages, "# Plan\n\n1. real")
    contents = [m["content"] for m in messages]
    assert "[qianfan-plan] I typed this" in contents
    assert len([c for c in contents if plan_file.is_plan_message(c)]) == 1


def test_a_normal_answer_that_starts_with_the_prefix_is_kept():
    """#236: only the generated sentence is the note; a same-prefix answer stays."""
    from backend.core.agent.nodes import _drop_plan_notes, _ensure_plan_note

    answer = {"role": "assistant", "content": "计划已更新到第 3 版后，建议先跑测试。"}
    messages = [{"role": "user", "content": "go"}, answer]

    _ensure_plan_note(messages, 4)

    assert answer in messages
    notes = [m for m in messages if _is_plan_note_text(m.get("content"))]
    assert len(notes) == 1
    assert notes[0]["content"] == "计划已更新到第 4 版。"

    _drop_plan_notes(messages)

    assert answer in messages
    assert not any(_is_plan_note_text(m.get("content")) for m in messages)


def test_deleted_file_means_no_plan(tmp_path):
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    llm = _RecordingLLM(final_answer="done")
    tm = make_manager(settings, llm)
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    task = _wait(tm, task_id)
    assert task.status.value == "INTERRUPTED"
    assert llm.transcripts
    workspace = Path(task.workspace)
    plan_file.write_plan(workspace, task_id, "# Plan\n\n1. first")

    initial_count = len(llm.transcripts)
    tm.send_message(task_id, "go")
    planned = _wait(tm, task_id)
    assert planned.status.value == "INTERRUPTED"
    before_count = len(llm.transcripts)
    assert before_count > initial_count
    assert any(_plan_messages(transcript) for transcript in llm.transcripts)

    plan_file.plan_path(workspace, task_id).unlink()
    tm.send_message(task_id, "again")
    after_delete = _wait(tm, task_id)
    assert after_delete.status.value == "INTERRUPTED"
    assert after_delete.status.value != "FAILED"
    assert len(llm.transcripts) > before_count
    for transcript in llm.transcripts[before_count:]:
        assert _plan_messages(transcript) == []


def test_model_write_to_the_plan_file_is_used_next_round(tmp_path):
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    _wait(tm, task_id)
    workspace = Path(tm.get_task(task_id).workspace)
    rel = f".qianfan/plans/{task_id}.md"
    llm = _RecordingLLM(
        tool_calls=[
            {
                "id": "w1",
                "name": "write",
                "arguments": {"path": rel, "content": "# Plan\n\n1. model edit"},
            }
        ],
        final_answer="done",
    )
    # Replace the manager's client for this direct runtime below.
    from backend.core.agent.nodes import AgentRuntime

    runtime = AgentRuntime(
        task_id,
        tm,
        llm=llm,
        tools=tm._tools,
        tool_schemas=tm._tool_schemas,
    )
    state = {
        "task_id": task_id,
        "mode": "build",
        "messages": [{"role": "user", "content": "write the plan file"}],
        "plan_text": "",
        "plan_version": 0,
        "plan_hash": "",
        "steps": [],
        "status": "RUNNING",
        "stop_requested": False,
        "step_index": 0,
        "round_steps": 0,
        "final_answer": "",
        "error": "",
        "_last_action": "",
        "_current_tool_calls": [],
        "subtasks": [],
    }
    runtime.agent(state)  # tool round
    runtime.tool_node(state)  # execute the write
    runtime.agent(state)  # same round: the edit must NOT be visible yet

    assert _plan_messages(llm.transcripts[-1]) == []
    assert not any(
        m.get("role") == "assistant"
        and _is_plan_note_text(m.get("content"))
        for m in state["messages"]
    )

    state["round_steps"] = 0  # a new round starts (manager resets the budget)
    runtime.agent(state)  # next round: the file is read and wins

    assert "model edit" in _plan_messages(llm.transcripts[-1])[0]
    notes = [
        m
        for m in state["messages"]
        if m.get("role") == "assistant"
        and _is_plan_note_text(m.get("content"))
    ]
    assert len(notes) == 1
    assert "第 1 版" in notes[0]["content"]
    assert (workspace / ".qianfan" / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_put_plan_requires_text(tmp_path):
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    task = _wait(tm, task_id)
    workspace = Path(task.workspace)

    client = TestClient(app, base_url="http://localhost")
    client.__enter__()
    getattr(client.app, "state").task_manager = tm
    try:
        r = client.put(f"/api/tasks/{task_id}/plan", json={})
        assert r.status_code == 422
        assert not plan_file.plan_path(workspace, task_id).exists()
    finally:
        client.__exit__(None, None, None)


def test_build_mode_does_not_create_a_plan_file(tmp_path):
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient(final_answer="done"))
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    task = _wait(tm, task_id)

    assert task.status.value == "INTERRUPTED"
    assert task.plan_version == 0
    assert not plan_file.plan_path(Path(task.workspace), task_id).exists()


def test_non_utf8_plan_is_a_readable_conflict(tmp_path, caplog, app_log_capture):
    """A non-UTF-8 plan is a readable conflict (409), with a sanitised detail.

    #260 rework (LOW-3): the detail used to carry the ``PlanError`` text — the
    absolute plan path plus the decoder error — straight to the frontend, which
    renders it verbatim. It is now generic (the same discipline as the trace
    500) and the full cause goes to the server log.
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    task = _wait(tm, task_id)
    path = plan_file.plan_path(Path(task.workspace), task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("# 计划\n".encode("gbk"))

    client = TestClient(app, base_url="http://localhost")
    client.__enter__()
    getattr(client.app, "state").task_manager = tm
    app_log_capture("api.routes")
    try:
        with caplog.at_level(logging.ERROR):
            got = client.get(f"/api/tasks/{task_id}/plan")
            assert got.status_code == 409
            detail = got.json()["detail"]
            assert "cannot be read" in detail
            assert str(path) not in detail  # no absolute path to the client
            assert "UTF-8" in caplog.text  # the cause is in the log

            sent = client.post(f"/api/tasks/{task_id}/messages", json={"input": "go"})
            assert sent.status_code == 409
            sent_detail = sent.json()["detail"]
            assert "cannot be read" in sent_detail
            assert str(path) not in sent_detail
    finally:
        client.__exit__(None, None, None)


def test_non_utf8_plan_fails_the_run(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    monkeypatch.setattr(tm, "_start_run", lambda task_id: None)
    task_id = tm.create_task("p", "hi", workspace=str(workspace))
    path = plan_file.plan_path(workspace, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("# 计划\n".encode("gbk"))

    tm.run(task_id)

    task = tm.get_task(task_id)
    assert task is not None
    assert task.status.value == "FAILED"
    assert "UTF-8" in (task.error or "")


# ── #279 AC3 backend half: an unreadable plan is not an empty plan ──
def _lock_plan_reads(monkeypatch) -> None:
    """Make every ``.md`` read fail like a locked file (Windows AV / editor)."""
    real_read_text = Path.read_text

    def _locked(self, *args, **kwargs):
        if self.suffix == ".md":
            raise PermissionError(13, "Permission denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _locked)


def test_unreadable_plan_is_a_readable_conflict(tmp_path, monkeypatch, caplog, app_log_capture):
    """#279 AC3 backend half: GET /plan must not answer 200 with an empty plan.

    ``read_plan`` used to swallow the OSError into ``""``, so the frontend
    rendered an empty plan and allowed saving over a file it could not read —
    an empty-overwrite hole end to end. The failure now surfaces through the
    existing PlanError face (409 on GET and on continuation), and the client
    detail is sanitised (#260 rework LOW-3): the absolute path and the OS
    error go to the server log only.
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    task = _wait(tm, task_id)
    workspace = Path(task.workspace)
    plan_file.write_plan(workspace, task_id, "# 计划\n\n1. x")

    _lock_plan_reads(monkeypatch)

    client = TestClient(app, base_url="http://localhost")
    client.__enter__()
    getattr(client.app, "state").task_manager = tm
    app_log_capture("api.routes")
    try:
        with caplog.at_level(logging.ERROR):
            got = client.get(f"/api/tasks/{task_id}/plan")
            assert got.status_code == 409
            detail = got.json()["detail"]
            assert "plan" in detail.lower()
            # #260 rework (LOW-3): no absolute path / OS text to the client.
            assert str(plan_file.plan_path(workspace, task_id)) not in detail
            assert "Permission denied" not in detail
            assert "plan read failed" in caplog.text  # the cause is in the log

            # Continuation refuses too: a round must not start on a plan the
            # backend could not read (it would silently run without it).
            sent = client.post(f"/api/tasks/{task_id}/messages", json={"input": "go"})
            assert sent.status_code == 409
            assert "cannot be read" in sent.json()["detail"]
    finally:
        client.__exit__(None, None, None)


def test_transient_plan_lock_does_not_fail_the_round(
    tmp_path, monkeypatch, caplog, app_log_capture
):
    """#260 rework (MEDIUM-2): a transient plan lock keeps the round alive.

    Windows AV scanners / editors lock a file briefly. The mid-round refresh
    (G-34) used to let that ``PlanError`` fail the WHOLE round; it now keeps
    the plan the round started with and warns. A PERSISTENT failure still
    surfaces where the user can act — GET /plan 409 + the frontend's
    save-blocked guard (#279 AC3 end to end, unchanged).
    """
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    llm = _RecordingLLM(final_answer="done")
    tm = make_manager(settings, llm)
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    _wait(tm, task_id)
    workspace = Path(tm.get_task(task_id).workspace)
    plan_file.write_plan(workspace, task_id, "# Plan\n\n1. locked mid-round")

    # Round 2 reads the plan normally, so the checkpoint carries it: round 3
    # must run on THAT when the file cannot be read mid-round.
    tm.send_message(task_id, "first")
    _wait(tm, task_id)

    real_read_plan = plan_file.read_plan
    calls = {"n": 0}

    def _transient_lock(ws, tid):
        calls["n"] += 1
        if calls["n"] == 1:
            return real_read_plan(ws, tid)  # the request-path pre-check passes
        raise plan_file.PlanIOError(
            "plan file cannot be read (PermissionError: locked)"
        )

    monkeypatch.setattr(plan_file, "read_plan", _transient_lock)
    app_log_capture("agent.runtime")
    llm.transcripts.clear()
    tm.send_message(task_id, "go")
    task = _wait(tm, task_id)

    # The round finished on the plan it started with — not FAILED.
    assert task.status.value == "INTERRUPTED"
    assert calls["n"] >= 2  # the worker seed and the mid-round refresh both ran
    assert "plan seed failed" in caplog.text  # worker thread: kept the checkpoint's plan
    assert "plan refresh failed" in caplog.text  # node: kept the round's plan
    assert any(
        "1. locked mid-round" in text for text in _plan_messages(llm.transcripts[0])
    )


def test_read_plan_distinguishes_missing_from_unreadable(tmp_path, monkeypatch):
    """#279 AC3 backend half: "" means "no plan file", never "could not read"."""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    path = plan_file.plan_path(workspace, "t1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# 计划\n", encoding="utf-8")

    # Missing file stays the normal empty case.
    assert plan_file.read_plan(workspace, "absent") == ""

    # A file that exists but cannot be read raises instead of reading empty.
    _lock_plan_reads(monkeypatch)
    with pytest.raises(plan_file.PlanError, match="cannot be read"):
        plan_file.read_plan(workspace, "t1")


def test_old_plan_never_reaches_the_summarizer(tmp_path):
    settings = make_settings(
        tmp_path,
        context_token_budget=1,
        context_keep_recent=1,
        context_compress_strategy="summarize",
    )
    llm = _RecordingLLM(final_answer="summary")
    tm = make_manager(settings, llm)
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    _wait(tm, task_id)
    plan_file.write_plan(Path(settings.artifacts_path), task_id, "# Plan\n\n1. latest")

    from backend.core.agent.nodes import AgentRuntime

    runtime = AgentRuntime(task_id, tm, llm=llm, tools=[], tool_schemas=[])
    state = {
        "task_id": task_id,
        "mode": "build",
        "messages": [
            {"role": "user", "content": plan_file.render_plan_message("# Plan\n\n1. stale")},
            *[{"role": "user", "content": "x" * 2000} for _ in range(3)],
            {"role": "assistant", "content": "y" * 2000},
        ],
        "plan_text": "",
        "plan_version": 1,
        "plan_hash": plan_file.plan_hash("# Plan\n\n1. stale"),
        "steps": [],
        "status": "RUNNING",
        "stop_requested": False,
        "step_index": 0,
        "round_steps": 0,
        "final_answer": "",
        "error": "",
        "_last_action": "",
        "_current_tool_calls": [],
        "subtasks": [],
    }
    built = runtime._build_messages(state, "system")

    assert llm.transcripts, "the summarizer never ran"
    assert all("stale" not in str(m.get("content")) for m in llm.transcripts[0])
    assert "stale" not in str(built)
    plans = [m for m in built if plan_file.is_plan_message(m.get("content"))]
    assert len(plans) == 1
    assert "latest" in plans[0]["content"]


def test_rest_plan_get_and_put(tmp_path):
    settings = make_settings(tmp_path, checkpoint_enabled=True)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    task_id = tm.create_task("p", "hi", workspace=str(settings.artifacts_path))
    _wait(tm, task_id)

    client = TestClient(app, base_url="http://localhost")
    client.__enter__()
    getattr(client.app, "state").task_manager = tm
    try:
        empty = client.get(f"/api/tasks/{task_id}/plan").json()["data"]
        assert empty == {"text": "", "version": 0}
        saved = client.put(f"/api/tasks/{task_id}/plan", json={"text": "# Plan\n\n1. api"})
        assert saved.status_code == 200
        assert saved.json()["data"]["version"] == 1
        loaded = client.get(f"/api/tasks/{task_id}/plan").json()["data"]
        assert loaded["text"] == "# Plan\n\n1. api"
    finally:
        client.__exit__(None, None, None)
