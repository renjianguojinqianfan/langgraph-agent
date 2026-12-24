"""#343/#400: per-round write/edit/shell change capture, storage and review API.

The contract is ``docs/specs/workspace-files-changes-ui.md`` §5.1–5.3. These
tests exercise the real tool path (``AgentRuntime.tool_node`` through a
scripted mock LLM) plus the store seam directly for round-end behaviour and
the caps, and the HTTP faces of both read-only endpoints.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.core.llm.client import LLMResponse, MockLLMClient
from backend.main import app
from backend.services.auth import TokenIssuer
from backend.services.changes import (
    ChangesRecorder,
    ChangesStore,
    PendingShellCapture,
)
from backend.tests.conftest import make_manager, make_settings


def _wait(tm: Any, task_id: str, timeout: float = 15.0) -> Any:
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = tm.get_task(task_id)
        if task and task.status.value in ("INTERRUPTED", "FAILED"):
            return task
        time.sleep(0.05)
    return tm.get_task(task_id)


def _run_task(tmp_path: Path, tool_calls: list[dict], workspace: Path, **settings_overrides):
    settings = make_settings(tmp_path, **settings_overrides)
    mock = MockLLMClient(tool_calls=tool_calls, final_answer="done")
    tm = make_manager(settings, mock)
    task_id = tm.create_task("changes", "do it", workspace=str(workspace))
    task = _wait(tm, task_id)
    assert task is not None
    return settings, tm, task_id, task


# ── capture through the real tool path ──
def test_write_round_is_captured_and_readable(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [
            {
                "id": "call_1",
                "name": "write",
                "arguments": {"path": "notes/a.txt", "content": "one\ntwo\n"},
            }
        ],
        ws,
    )
    assert task.status.value == "INTERRUPTED"

    summary = tm.changes.read_round(task_id, 1)
    assert summary["round"] == 1
    assert summary["total"] == 1
    assert summary["truncated"] is False
    assert summary["added"] == 2
    assert summary["deleted"] == 0

    entry = summary["files"][0]
    assert entry["path"] == "notes/a.txt"
    assert entry["display"] == "notes/a.txt"
    assert entry["status"] == "added"
    assert entry["binary"] is False
    assert entry["oversized"] is False

    detail = tm.changes.read_detail(task_id, 1, entry["index"])
    assert detail is not None
    assert detail["status"] == "added"
    assert detail["hunks"] == [
        {
            "oldStart": 0,
            "oldLines": 0,
            "newStart": 1,
            "newLines": 2,
            "lines": ["+one", "+two"],
        }
    ]

    round_dir = settings.changes_path / task_id / "1"
    record_dir = next(p for p in round_dir.iterdir() if p.is_dir())
    assert (record_dir / "meta.json").is_file()
    assert (record_dir / "after").read_text(encoding="utf-8") == "one\ntwo\n"
    assert not (record_dir / "before").exists()


def test_repeated_edits_merge_into_one_net_change(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "f.txt").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [
            {
                "id": "call_1",
                "name": "edit",
                "arguments": {"path": "f.txt", "old_string": "alpha", "new_string": "ALPHA"},
            },
            {
                "id": "call_2",
                "name": "edit",
                "arguments": {"path": "f.txt", "old_string": "beta", "new_string": "BETA"},
            },
        ],
        ws,
    )
    assert task.status.value == "INTERRUPTED"

    summary = tm.changes.read_round(task_id, 1)
    assert summary["total"] == 1
    entry = summary["files"][0]
    assert entry["path"] == "f.txt"
    assert entry["status"] == "modified"
    assert entry["added"] == 2
    assert entry["deleted"] == 2

    detail = tm.changes.read_detail(task_id, 1, entry["index"])
    assert detail is not None
    flat = [line for hunk in detail["hunks"] for line in hunk["lines"]]
    assert "-alpha" in flat and "+ALPHA" in flat
    assert "-beta" in flat and "+BETA" in flat
    assert "-gamma" not in flat and "+gamma" not in flat


def test_first_touch_before_and_round_end_after_include_later_changes(tmp_path: Path) -> None:
    """The first success saves the original; finalize re-reads the current file.

    An out-of-band write between tool calls is not itself listed, but its bytes
    on an already-touched file are part of the round-end ``after`` — the UI
    must say the set is not a full workspace diff.
    """
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "f.txt").write_text("one\ntwo\n", encoding="utf-8")
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    recorder = ChangesRecorder(store, "task-1", ws)

    handle = recorder.begin(
        1, "edit", {"path": "f.txt"}, "call_1"
    )
    assert handle is not None
    (ws / "f.txt").write_text("ONE\ntwo\n", encoding="utf-8")
    recorder.commit(handle)

    # The agent's round ends later; an out-of-band writer outside any captured
    # tool window appended a line in between. Finalize must include it on the
    # already-touched file, and the other new file must stay unlisted.
    (ws / "f.txt").write_text("ONE\ntwo\nthree\n", encoding="utf-8")
    (ws / "from-shell.txt").write_text("not captured\n", encoding="utf-8")
    store.finalize_round("task-1", 1, ws)

    summary = store.read_round("task-1", 1)
    assert summary["total"] == 1
    assert [f["path"] for f in summary["files"]] == ["f.txt"]
    # Net diff is original -> current: the edit plus the later out-of-band line.
    assert summary["added"] == 2
    assert summary["deleted"] == 1

    detail = store.read_detail("task-1", 1, summary["files"][0]["index"])
    assert detail is not None
    flat = [line for hunk in detail["hunks"] for line in hunk["lines"]]
    assert "-one" in flat and "+ONE" in flat
    assert "+three" in flat


def test_failed_write_is_not_recorded(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [
            {
                "id": "call_bad",
                "name": "write",
                "arguments": {"path": "../escape.txt", "content": "nope"},
            }
        ],
        ws,
    )
    assert task.status.value == "INTERRUPTED"
    assert tm.changes.read_round(task_id, 1)["total"] == 0
    assert not (tmp_path / "escape.txt").exists()


def test_blocked_write_is_not_recorded(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    policy = '[{"tool":"write","pattern":"forbidden","reason":"blocked by test"}]'
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [
            {
                "id": "call_blocked",
                "name": "write",
                "arguments": {"path": "forbidden.txt", "content": "nope"},
            }
        ],
        ws,
        policy_rules=policy,
    )
    assert task.status.value == "INTERRUPTED"
    assert tm.changes.read_round(task_id, 1)["total"] == 0
    assert not (ws / "forbidden.txt").exists()


def test_round_without_changes_is_empty(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, task = _run_task(tmp_path, [], ws)
    assert tm.changes.read_round(task_id, 1) == {
        "round": 1,
        "total": 0,
        "truncated": False,
        "added": 0,
        "deleted": 0,
        "files": [],
    }


# ── caps, binary and coarse diffs ──
def _record(
    store: ChangesStore,
    task_id: str = "task-1",
    round_no: int = 1,
    path: str = "f.txt",
    *,
    before: bytes | None = None,
    after: bytes | None = None,
    tool_call_id: str = "call_1",
) -> None:
    store.record(
        task_id,
        round_no,
        path,
        before_existed=before is not None,
        before=before,
        after=after,
        tool_call_id=tool_call_id,
    )


def test_binary_write_is_flagged_and_stores_no_content(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, _task = _run_task(
        tmp_path,
        [
            {
                "id": "call_bin",
                "name": "write",
                "arguments": {"path": "bin.dat", "content": "a\x00b"},
            }
        ],
        ws,
    )
    summary = tm.changes.read_round(task_id, 1)
    assert summary["files"][0]["binary"] is True
    detail = tm.changes.read_detail(task_id, 1, summary["files"][0]["index"])
    assert detail is not None
    assert detail["binary"] is True
    assert detail["hunks"] == []
    record_dir = next(
        p for p in (settings.changes_path / task_id / "1").iterdir() if p.is_dir()
    )
    assert not (record_dir / "after").exists()
    assert not (record_dir / "before").exists()


def test_invalid_utf8_before_is_binary(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "f.txt").write_bytes(b"\xff\xfe")
    store = ChangesStore(make_settings(tmp_path))
    _record(store, before=b"\xff\xfe", after=b"\xff\xfe")
    summary = store.read_round("task-1", 1)
    assert summary["files"][0]["binary"] is True
    detail = store.read_detail("task-1", 1, summary["files"][0]["index"])
    assert detail is not None and detail["hunks"] == []


def test_oversized_file_stores_no_content_and_no_diff(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    store = ChangesStore(settings, max_file_bytes=4)
    _record(store, after=b"0123456789")
    summary = store.read_round("task-1", 1)
    entry = summary["files"][0]
    assert entry["oversized"] is True
    assert entry["added"] == 0 and entry["deleted"] == 0
    detail = store.read_detail("task-1", 1, entry["index"])
    assert detail is not None
    assert detail["oversized"] is True
    assert detail["hunks"] == []
    record_dir = next(p for p in (settings.changes_path / "task-1" / "1").iterdir() if p.is_dir())
    assert not (record_dir / "after").exists()


def test_round_byte_cap_marks_the_overflowing_file(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    store = ChangesStore(settings, max_file_bytes=100, max_round_bytes=10)
    _record(store, path="a.txt", after=b"123456")
    _record(store, path="b.txt", after=b"123456")
    summary = store.read_round("task-1", 1)
    by_path = {entry["path"]: entry for entry in summary["files"]}
    assert by_path["a.txt"]["oversized"] is False
    assert by_path["b.txt"]["oversized"] is True


def test_max_files_reports_full_total_and_truncates_the_list(tmp_path: Path) -> None:
    from backend.services.changes import CHANGES_MAX_FILES

    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    for i in range(CHANGES_MAX_FILES + 5):
        _record(store, path=f"f{i:04d}.txt", after=b"x\n")
    summary = store.read_round("task-1", 1)
    assert summary["total"] == CHANGES_MAX_FILES + 5
    assert summary["truncated"] is True
    assert len(summary["files"]) == CHANGES_MAX_FILES
    assert summary["files"][0]["path"] == "f0000.txt"
    assert summary["files"][-1]["path"] == f"f{CHANGES_MAX_FILES - 1:04d}.txt"


def test_diff_timeout_degrades_to_one_coarse_hunk(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    store = ChangesStore(settings, diff_timeout_sec=0.0)
    _record(
        store, before=b"one\ntwo\n", after=b"ONE\ntwo\nthree\n"
    )
    summary = store.read_round("task-1", 1)
    assert summary["added"] == 3
    assert summary["deleted"] == 2
    detail = store.read_detail("task-1", 1, summary["files"][0]["index"])
    assert detail is not None
    assert detail["coarse"] is True
    assert len(detail["hunks"]) == 1
    hunk = detail["hunks"][0]
    assert hunk["oldStart"] == 1 and hunk["oldLines"] == 2
    assert hunk["newStart"] == 1 and hunk["newLines"] == 3
    assert hunk["lines"] == ["-one", "-two", "+ONE", "+two", "+three"]


def test_rendered_lines_are_capped_and_marked_truncated(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    store = ChangesStore(settings, max_rendered_lines=4)
    _record(store, after=b"1\n2\n3\n4\n5\n6\n")
    summary = store.read_round("task-1", 1)
    detail = store.read_detail("task-1", 1, summary["files"][0]["index"])
    assert detail is not None
    assert detail["truncated"] is True
    assert sum(len(h["lines"]) for h in detail["hunks"]) == 4


# ── round lifecycle ──
def test_finalize_never_overwrites_a_finalized_round(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "f.txt").write_text("one\n", encoding="utf-8")
    store = ChangesStore(make_settings(tmp_path))
    _record(store, before=b"one\n", after=b"two\n")
    store.finalize_round("task-1", 1, ws)
    first = store.read_detail("task-1", 1, 0)
    assert first is not None

    (ws / "f.txt").write_text("completely different\n", encoding="utf-8")
    store.finalize_round("task-1", 1, ws)
    assert store.read_detail("task-1", 1, 0) == first


def test_a_new_round_does_not_touch_the_previous_round(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    store = ChangesStore(make_settings(tmp_path))
    _record(store, round_no=1, path="a.txt", after=b"one\n")
    store.finalize_round("task-1", 1, ws)
    round_one = store.read_detail("task-1", 1, 0)
    assert round_one is not None

    _record(store, round_no=2, path="a.txt", before=b"one\n", after=b"two\n")
    store.finalize_round("task-1", 2, ws)
    assert store.read_detail("task-1", 1, 0) == round_one
    round_two = store.read_round("task-1", 2)
    assert round_two["total"] == 1
    assert store.read_round("task-1", 1)["total"] == 1


def test_missing_workspace_keeps_the_last_captured_round(tmp_path: Path) -> None:
    """A moved/deleted workspace must not turn every touched file into deleted.

    Startup reconciliation finalizes persisted tasks; if the workspace is gone
    the round must stay exactly as captured (no meta or sidecar rewrite).
    """
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "f.txt").write_text("one\ntwo\n", encoding="utf-8")
    store = ChangesStore(make_settings(tmp_path))
    handle = ChangesRecorder(store, "task-1", ws).begin(
        1, "edit", {"path": "f.txt"}, "call_1"
    )
    assert handle is not None
    (ws / "f.txt").write_text("ONE\ntwo\n", encoding="utf-8")
    ChangesRecorder(store, "task-1", ws).commit(handle)

    captured = store.read_round("task-1", 1)
    captured_detail = store.read_detail("task-1", 1, captured["files"][0]["index"])
    assert captured["files"][0]["status"] == "modified"
    assert captured["added"] == 1
    assert captured["deleted"] == 1
    assert captured_detail is not None

    moved = tmp_path / "moved-ws"
    ws.rename(moved)
    store.finalize_round("task-1", 1, ws)
    store.finalize_task("task-1", ws)

    assert store.read_round("task-1", 1) == captured
    assert store.read_detail("task-1", 1, captured["files"][0]["index"]) == captured_detail
    assert captured["files"][0]["status"] != "deleted"


def test_missing_after_with_a_before_is_deleted(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "gone.txt").write_text("one\ntwo\n", encoding="utf-8")
    store = ChangesStore(make_settings(tmp_path))
    handle = ChangesRecorder(store, "task-1", ws).begin(
        1, "edit", {"path": "gone.txt"}, "call_1"
    )
    assert handle is not None
    (ws / "gone.txt").write_text("one\nTWO\n", encoding="utf-8")
    ChangesRecorder(store, "task-1", ws).commit(handle)
    (ws / "gone.txt").unlink()
    store.finalize_round("task-1", 1, ws)
    summary = store.read_round("task-1", 1)
    assert summary["files"][0]["status"] == "deleted"
    assert summary["deleted"] == 2


def test_task_cleanup_removes_the_round_directory(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, _task = _run_task(
        tmp_path,
        [
            {
                "id": "call_1",
                "name": "write",
                "arguments": {"path": "a.txt", "content": "x\n"},
            }
        ],
        ws,
    )
    assert (settings.changes_path / task_id).is_dir()
    result = tm.delete_task(task_id)
    assert result["cleanup"]["changes"] is True
    assert not (settings.changes_path / task_id).exists()
    assert tm.changes.read_round(task_id, 1)["total"] == 0


def test_startup_removes_orphan_task_dirs_and_keeps_real_rounds(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, _task = _run_task(
        tmp_path,
        [
            {
                "id": "call_1",
                "name": "write",
                "arguments": {"path": "a.txt", "content": "x\n"},
            }
        ],
        ws,
    )
    orphan = settings.changes_path / "orphan-task" / "1" / "0"
    orphan.mkdir(parents=True)
    (orphan / "meta.json").write_text('{"path":"x.txt"}', encoding="utf-8")
    tm.shutdown()

    tm2 = make_manager(settings, MockLLMClient(final_answer="done"))
    assert not (settings.changes_path / "orphan-task").exists()
    assert (settings.changes_path / task_id).is_dir()
    assert tm2.changes.read_round(task_id, 1)["total"] == 1


def test_restart_still_reads_old_rounds(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, _task = _run_task(
        tmp_path,
        [
            {
                "id": "call_1",
                "name": "write",
                "arguments": {"path": "a.txt", "content": "one\ntwo\n"},
            }
        ],
        ws,
    )
    tm.shutdown()

    tm2 = make_manager(settings, MockLLMClient(final_answer="done"))
    summary = tm2.changes.read_round(task_id, 1)
    assert summary["total"] == 1
    detail = tm2.changes.read_detail(task_id, 1, summary["files"][0]["index"])
    assert detail is not None
    assert [line for h in detail["hunks"] for line in h["lines"]] == ["+one", "+two"]


def test_tampered_meta_with_an_absolute_path_is_ignored(tmp_path: Path) -> None:
    """A hand-edited sidecar must not turn an absolute path into an API payload."""
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    _record(store, after=b"x\n")
    summary = store.read_round("task-1", 1)
    record_dir = next(p for p in (settings.changes_path / "task-1" / "1").iterdir() if p.is_dir())
    meta = json.loads((record_dir / "meta.json").read_text(encoding="utf-8"))
    meta["path"] = "C:\\secret\\outside.txt"
    meta["display"] = "C:\\secret\\outside.txt"
    (record_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    assert store.read_round("task-1", 1)["total"] == 0
    assert store.read_detail("task-1", 1, summary["files"][0]["index"]) is None


def test_crashed_reindex_is_recovered(tmp_path: Path) -> None:
    """A kill between reindex renames must not hide captured records."""
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    _record(store, path="a.txt", after=b"one\n")
    round_dir = settings.changes_path / "task-1" / "1"
    original = next(p for p in round_dir.iterdir() if p.is_dir())
    original.rename(round_dir / ".reindex-0")

    summary = store.read_round("task-1", 1)
    assert summary["total"] == 1
    assert summary["files"][0]["path"] == "a.txt"
    detail = store.read_detail("task-1", 1, summary["files"][0]["index"])
    assert detail is not None
    assert detail["hunks"][0]["lines"] == ["+one"]


def test_concurrent_tasks_keep_separate_task_directories(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)

    def worker(task_id: str) -> None:
        for i in range(12):
            _record(store, task_id=task_id, path=f"{task_id}-{i}.txt", after=b"x\n")

    threads = [threading.Thread(target=worker, args=(f"task{n}",)) for n in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    for n in range(3):
        summary = store.read_round(f"task{n}", 1)
        assert summary["total"] == 12
        assert all(entry["path"].startswith(f"task{n}-") for entry in summary["files"])


# ── read-only API ──
def _api_client(tmp_path: Path, *, auth: bool = False):
    ws = tmp_path / "ws"
    ws.mkdir()
    settings = make_settings(
        tmp_path,
        auth_enabled=auth,
        auth_token="secret" if auth else "changeme",
    )
    mock = MockLLMClient(
        tool_calls=[
            {
                "id": "call_1",
                "name": "write",
                "arguments": {"path": "a.txt", "content": "one\ntwo\n"},
            },
            {
                "id": "call_2",
                "name": "write",
                "arguments": {"path": "b.txt", "content": "bee\n"},
            },
        ],
        final_answer="done",
    )
    tm = make_manager(settings, mock)
    task_id = tm.create_task("api", "write files", workspace=str(ws))
    assert _wait(tm, task_id).status.value == "INTERRUPTED"
    client = TestClient(app, base_url="http://localhost")
    client.__enter__()
    state = getattr(client.app, "state")
    state.task_manager = tm
    state.settings = settings
    if auth:
        state.auth = TokenIssuer(settings.auth_token, settings.auth_token_ttl_sec)
    return client, tm, task_id, settings


def test_changes_api_lists_and_reads_one_diff(tmp_path: Path) -> None:
    client, _tm, task_id, _settings = _api_client(tmp_path)
    try:
        r = client.get(f"/api/tasks/{task_id}/changes", params={"round": 1})
        assert r.status_code == 200
        body = r.json()["data"]
        assert body["round"] == 1
        assert body["total"] == 2
        assert body["truncated"] is False
        assert body["added"] == 3
        assert [f["path"] for f in body["files"]] == ["a.txt", "b.txt"]
        assert body["files"][0]["status"] == "added"

        index = body["files"][0]["index"]
        d = client.get(f"/api/tasks/{task_id}/changes/1/{index}")
        assert d.status_code == 200
        detail = d.json()["data"]
        assert detail["path"] == "a.txt"
        assert detail["coarse"] is False
        assert detail["hunks"][0]["lines"] == ["+one", "+two"]

        empty = client.get(f"/api/tasks/{task_id}/changes", params={"round": 9})
        assert empty.status_code == 200
        assert empty.json()["data"] == {
            "round": 9,
            "total": 0,
            "truncated": False,
            "added": 0,
            "deleted": 0,
            "files": [],
        }
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize("round_value", [None, "", "0", "-2", "abc", "1.5"])
def test_changes_api_rejects_an_invalid_round_as_400(
    tmp_path: Path, round_value: str | None
) -> None:
    client, _tm, task_id, _settings = _api_client(tmp_path)
    try:
        params = {} if round_value is None else {"round": round_value}
        r = client.get(f"/api/tasks/{task_id}/changes", params=params)
        assert r.status_code == 400, r.text
        d = client.get(f"/api/tasks/{task_id}/changes/{round_value or 'x'}/0")
        assert d.status_code == 400, d.text
    finally:
        client.__exit__(None, None, None)


def test_changes_api_unknown_task_and_index(tmp_path: Path) -> None:
    client, _tm, task_id, _settings = _api_client(tmp_path)
    try:
        assert client.get("/api/tasks/nope/changes", params={"round": 1}).status_code == 404
        assert client.get("/api/tasks/nope/changes/1/0").status_code == 404
        r = client.get(f"/api/tasks/{task_id}/changes/1/999")
        assert r.status_code == 404
        r = client.get(f"/api/tasks/{task_id}/changes/1/abc")
        assert r.status_code == 400
    finally:
        client.__exit__(None, None, None)


def test_changes_api_never_leaks_a_storage_path(tmp_path: Path) -> None:
    client, _tm, task_id, settings = _api_client(tmp_path)
    try:
        responses = [
            client.get(f"/api/tasks/{task_id}/changes", params={"round": 1}),
            client.get(f"/api/tasks/{task_id}/changes/1/0"),
        ]
        for response in responses:
            text = response.text
            assert str(settings.changes_path) not in text
            assert str(tmp_path) not in text
            assert settings.changes_path.as_posix() not in text
    finally:
        client.__exit__(None, None, None)


def test_changes_api_requires_auth(tmp_path: Path) -> None:
    client, _tm, task_id, _settings = _api_client(tmp_path, auth=True)
    try:
        assert client.get(f"/api/tasks/{task_id}/changes", params={"round": 1}).status_code == 401
        assert client.get(f"/api/tasks/{task_id}/changes/1/0").status_code == 401
        issuer = getattr(client.app, "state").auth
        token, _ = issuer.issue()
        headers = {"Authorization": f"Bearer {token}"}
        assert (
            client.get(
                f"/api/tasks/{task_id}/changes", params={"round": 1}, headers=headers
            ).status_code
            == 200
        )
        assert (
            client.get(f"/api/tasks/{task_id}/changes/1/0", headers=headers).status_code
            == 200
        )
    finally:
        client.__exit__(None, None, None)


def test_changes_api_rejects_query_token_on_rest_reads(tmp_path: Path) -> None:
    client, _tm, task_id, _settings = _api_client(tmp_path, auth=True)
    try:
        issuer = getattr(client.app, "state").auth
        token, _ = issuer.issue()
        # Only /events and /files/download accept ?token=; reads are header-only.
        assert (
            client.get(
                f"/api/tasks/{task_id}/changes", params={"round": 1, "token": token}
            ).status_code
            == 401
        )
    finally:
        client.__exit__(None, None, None)


# ── #343 review fix: subagent attribution + configuration ───────────────────
def test_subagent_write_is_captured_on_the_parent_round(tmp_path: Path) -> None:
    """A subtask is not an independent Task: its write/edit belongs to the
    parent task and the parent round that triggered the spawn (spec §5.1)."""
    from backend.core.agent.subagent import SubAgentExecutor, SubTaskSpec

    ws = tmp_path / "ws"
    ws.mkdir()
    settings = make_settings(tmp_path)
    mock = MockLLMClient(tool_calls=[], final_answer="parked")
    tm = make_manager(settings, mock)
    task_id = tm.create_task("parent", "park", workspace=str(ws))
    assert _wait(tm, task_id).status.value == "INTERRUPTED"

    # Wiring: TaskManager hands the executor its live store (construction order).
    assert tm._subagent is not None
    assert tm._subagent.changes is tm.changes

    mock.tool_calls = [
        {
            "id": "sub-write",
            "name": "write",
            "arguments": {"path": "sub/out.txt", "content": "hello\nworld\n"},
        }
    ]
    mock._turn = 0
    mock.final_answer = "subtask done"
    subtask_id = "parent:sub:capture"
    result = SubAgentExecutor(tm, settings, tm.changes).run_subtask(
        SubTaskSpec(
            subtask_id=subtask_id,
            name="writer",
            instruction="write it",
            parent_task_id=task_id,
            round_no=1,
        )
    )
    assert result.status == "completed", result.error

    summary = tm.changes.read_round(task_id, 1)
    assert summary["total"] == 1
    entry = summary["files"][0]
    assert entry["path"] == "sub/out.txt"
    assert entry["status"] == "added"
    detail = tm.changes.read_detail(task_id, 1, entry["index"])
    assert detail is not None
    assert detail["hunks"][0]["lines"] == ["+hello", "+world"]

    # The child graph must not also record round 1 under the subtask id.
    assert tm.changes.read_round(subtask_id, 1)["total"] == 0
    assert not (settings.changes_path / subtask_id).exists()


class _SpawnThenWriteMock(MockLLMClient):
    """One client for both graphs: the parent delegates, the subtask writes."""

    MARKER = "子任务写文件"

    def __init__(self) -> None:
        super().__init__(plan=["委托子任务"], final_answer="主任务结束")
        self.parent_turns = 0
        self.child_turns = 0

    @staticmethod
    def _user_text(messages: list[dict[str, Any]]) -> str:
        return " ".join(
            str(m.get("content") or "") for m in messages if m.get("role") == "user"
        )

    def complete(self, messages, tools=None, **kwargs):
        if not tools:
            return LLMResponse(content=json.dumps(self.plan))
        if self.MARKER in self._user_text(messages):
            self.child_turns += 1
            if self.child_turns == 1:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        {
                            "id": "sub-write",
                            "name": "write",
                            "arguments": {
                                "path": "from-sub/task.txt",
                                "content": "subtask\n",
                            },
                        }
                    ],
                )
            return LLMResponse(content="子任务写好了")
        self.parent_turns += 1
        if self.parent_turns == 1:
            return LLMResponse(
                content="",
                tool_calls=[
                    {
                        "id": "spawn-1",
                        "name": "spawn_subagent",
                        "arguments": {
                            "name": "writer",
                            "instruction": f"{self.MARKER}：写出报告",
                        },
                    }
                ],
            )
        return LLMResponse(content=self.final_answer)


def test_spawn_tool_propagates_the_round_to_the_subtask_capture(tmp_path: Path) -> None:
    """The round comes from the parent's tool_node contextvar, not from the
    subtask graph (whose own ``round_no`` is always 1)."""
    ws = tmp_path / "ws"
    ws.mkdir()
    settings = make_settings(tmp_path)
    tm = make_manager(settings, _SpawnThenWriteMock())
    task_id = tm.create_task("parent", "派个子任务", workspace=str(ws))
    task = _wait(tm, task_id)
    assert task is not None and task.status.value == "INTERRUPTED"

    summary = tm.changes.read_round(task_id, 1)
    assert summary["total"] == 1
    assert summary["files"][0]["path"] == "from-sub/task.txt"
    assert summary["files"][0]["status"] == "added"
    detail = tm.changes.read_detail(task_id, 1, summary["files"][0]["index"])
    assert detail is not None
    assert ["+subtask"] in [hunk["lines"] for hunk in detail["hunks"]]


def test_changes_path_resolves_relative_and_empty_values(tmp_path: Path) -> None:
    from backend.config import PROJECT_ROOT
    from backend.tests.conftest import make_isolated_settings

    relative = make_isolated_settings(
        data_dir=str(tmp_path), changes_dir="relative/changes"
    )
    assert relative.changes_path == PROJECT_ROOT / "relative" / "changes"

    default = make_isolated_settings(data_dir=str(tmp_path), changes_dir="")
    assert default.changes_path == tmp_path / "changes"


# ── #400: shell write capture (spec §5.1 shell 快照契约) ─────────────────────
BASH_SHELL = {"shell": "bash"}


def _shell_call(call_id: str, command: str) -> dict[str, Any]:
    return {
        "id": call_id,
        "name": "shell",
        "arguments": {"command": command, **BASH_SHELL},
    }


def test_shell_new_and_overwrite_are_captured(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "f.txt").write_text("old\nkeep\n", encoding="utf-8")
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [
            _shell_call(
                "sh_1",
                "printf '%s\\n' new keep extra > f.txt && "
                "mkdir -p sub && printf '%s\\n' a b > sub/out.txt",
            )
        ],
        ws,
    )
    assert task.status.value == "INTERRUPTED"

    summary = tm.changes.read_round(task_id, 1)
    assert summary["total"] == 2
    by_path = {f["path"]: f for f in summary["files"]}
    assert by_path["f.txt"]["status"] == "modified"
    assert by_path["sub/out.txt"]["status"] == "added"

    detail = tm.changes.read_detail(task_id, 1, by_path["f.txt"]["index"])
    assert detail is not None
    flat = [line for hunk in detail["hunks"] for line in hunk["lines"]]
    assert "-old" in flat and "+new" in flat and "+extra" in flat and " keep" in flat


def test_shell_nonzero_exit_still_records_actual_disk_changes(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [_shell_call("sh_fail", "printf 'partial\\n' > partial.txt; exit 7")],
        ws,
    )
    assert task.status.value == "INTERRUPTED"
    assert (ws / "partial.txt").is_file()

    summary = tm.changes.read_round(task_id, 1)
    assert summary["total"] == 1
    entry = summary["files"][0]
    assert entry["path"] == "partial.txt"
    assert entry["status"] == "added"
    detail = tm.changes.read_detail(task_id, 1, entry["index"])
    assert detail is not None
    assert detail["hunks"][0]["lines"] == ["+partial"]


def test_blocked_shell_is_not_recorded(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    policy = '[{"tool":"shell","pattern":"forbidden","reason":"blocked by test"}]'
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [_shell_call("sh_blocked", "printf 'x\\n' > forbidden.txt")],
        ws,
        policy_rules=policy,
    )
    assert task.status.value == "INTERRUPTED"
    assert tm.changes.read_round(task_id, 1)["total"] == 0
    assert not (ws / "forbidden.txt").exists()


def test_shell_delete_and_create_then_delete_semantics(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "old.txt").write_text("l1\nl2\nl3\n", encoding="utf-8")
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [
            _shell_call(
                "sh_1",
                "printf 'tmp\\n' > ephemeral.txt && rm ephemeral.txt && "
                "printf 'keep\\n' > later_deleted.txt",
            ),
            _shell_call("sh_2", "rm old.txt && rm later_deleted.txt"),
        ],
        ws,
    )
    assert task.status.value == "INTERRUPTED"

    summary = tm.changes.read_round(task_id, 1)
    by_path = {f["path"]: f for f in summary["files"]}
    assert set(by_path) == {"old.txt", "later_deleted.txt"}
    assert by_path["old.txt"]["status"] == "deleted"
    assert by_path["old.txt"]["deleted"] == 3
    assert by_path["old.txt"]["added"] == 0
    assert by_path["later_deleted.txt"]["status"] == "deleted"
    assert by_path["later_deleted.txt"]["added"] == 0
    assert by_path["later_deleted.txt"]["deleted"] == 0


def test_two_shell_and_edit_calls_merge_into_first_touch_before(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "f.txt").write_text("base\n", encoding="utf-8")
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [
            _shell_call("sh_1", "printf 's1\\n' > f.txt"),
            {
                "id": "ed_1",
                "name": "edit",
                "arguments": {"path": "f.txt", "old_string": "s1", "new_string": "s2"},
            },
            _shell_call("sh_2", "printf 's3\\n' >> f.txt"),
        ],
        ws,
    )
    assert task.status.value == "INTERRUPTED"

    summary = tm.changes.read_round(task_id, 1)
    assert summary["total"] == 1
    entry = summary["files"][0]
    assert entry["path"] == "f.txt"
    assert entry["status"] == "modified"
    detail = tm.changes.read_detail(task_id, 1, entry["index"])
    assert detail is not None
    flat = [line for hunk in detail["hunks"] for line in hunk["lines"]]
    assert "-base" in flat and "+s2" in flat and "+s3" in flat
    assert "s1" not in "".join(flat)


def test_shell_attribution_window_excludes_between_call_external_writes(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    recorder = ChangesRecorder(store, "task-1", ws)

    h1 = recorder.begin(1, "shell", {"command": "a"}, "sh_1")
    assert h1 is not None
    (ws / "a.txt").write_text("from shell 1\n", encoding="utf-8")
    recorder.commit(h1)

    # Outside any shell window (e.g. user IDE edit between two calls).
    (ws / "ide.txt").write_text("between shells\n", encoding="utf-8")

    h2 = recorder.begin(1, "shell", {"command": "b"}, "sh_2")
    assert h2 is not None
    (ws / "b.txt").write_text("from shell 2\n", encoding="utf-8")
    recorder.commit(h2)
    store.finalize_round("task-1", 1, ws)

    summary = store.read_round("task-1", 1)
    assert [f["path"] for f in summary["files"]] == ["a.txt", "b.txt"]


def test_shell_ignored_directories_are_not_captured(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "node_modules").mkdir()
    (ws / "node_modules" / "pre.txt").write_text("before\n", encoding="utf-8")
    command = "; ".join(
        [
            "mkdir -p node_modules .venv314 .venv-custom venv dist __pycache__ .git src",
            "printf 'x\\n' > node_modules/a.txt",
            "printf 'changed\\n' > node_modules/pre.txt",
            "printf 'x\\n' > .venv314/a.txt",
            "printf 'x\\n' > .venv-custom/a.txt",
            "printf 'x\\n' > venv/a.txt",
            "printf 'x\\n' > dist/a.txt",
            "printf 'x\\n' > __pycache__/a.txt",
            "printf 'x\\n' > .git/a.txt",
            "printf 'note\\n' > .venv-notes.txt",
            "printf 'ok\\n' > src/ok.txt",
        ]
    )
    settings, tm, task_id, task = _run_task(
        tmp_path, [_shell_call("sh_ign", command)], ws
    )
    assert task.status.value == "INTERRUPTED"

    summary = tm.changes.read_round(task_id, 1)
    assert [f["path"] for f in summary["files"]] == [".venv-notes.txt", "src/ok.txt"]


def test_shell_missing_before_and_budget_overflow_degrade_to_oversized(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "big.txt").write_text("b" * 32, encoding="utf-8")
    settings = make_settings(tmp_path)
    store = ChangesStore(settings, max_file_bytes=16, max_round_bytes=4096)
    recorder = ChangesRecorder(store, "task-big", ws)

    h = recorder.begin(1, "shell", {"command": "big"}, "sh_big")
    assert h is not None
    # After-side is tiny (< max_file_bytes): without a sticky before-side
    # degraded flag this would render a bogus diff from an empty before.
    (ws / "big.txt").write_text("small\n", encoding="utf-8")
    recorder.commit(h)

    summary = store.read_round("task-big", 1)
    assert summary["total"] == 1
    entry = summary["files"][0]
    assert entry["oversized"] is True
    detail = store.read_detail("task-big", 1, entry["index"])
    assert detail is not None and detail["hunks"] == []

    # Pre-read byte budget: before exceeds what the snapshot may cache, and an
    # untouched candidate outside the budget produces no record at all.
    (ws / "budget.txt").write_text("0123456789abcdef", encoding="utf-8")
    (ws / "untouched.txt").write_text("0123456789abcdef", encoding="utf-8")
    budget_store = ChangesStore(settings, max_file_bytes=1024, max_round_bytes=8)
    budget_rec = ChangesRecorder(budget_store, "task-budget", ws)
    h2 = budget_rec.begin(1, "shell", {"command": "budget"}, "sh_budget")
    assert h2 is not None
    (ws / "budget.txt").write_text("tiny\n", encoding="utf-8")
    budget_rec.commit(h2)

    summary2 = budget_store.read_round("task-budget", 1)
    assert summary2["total"] == 1
    assert summary2["files"][0]["path"] == "budget.txt"
    assert summary2["files"][0]["oversized"] is True
    b_dir = (
        settings.changes_path
        / "task-budget"
        / "1"
        / str(summary2["files"][0]["index"])
    )
    assert not (b_dir / "before").exists()
    assert not (b_dir / "after").exists()


def test_shell_capture_with_fixed_round_lands_on_parent_round(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    recorder = ChangesRecorder(store, "parent-task", ws, fixed_round=4)

    h = recorder.begin(1, "shell", {"command": "sh"}, "sh_sub")
    assert h is not None
    (ws / "sub.txt").write_text("sub\n", encoding="utf-8")
    recorder.commit(h)

    assert store.read_round("parent-task", 1)["total"] == 0
    assert store.read_round("parent-task", 4)["total"] == 1


def test_shell_capture_error_never_fails_tool_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("store exploded")

    monkeypatch.setattr(ChangesStore, "record", _boom)
    settings, tm, task_id, task = _run_task(
        tmp_path, [_shell_call("sh_err", "printf 'ok\\n' > ok.txt")], ws
    )
    assert task.status.value == "INTERRUPTED"
    assert (ws / "ok.txt").read_text(encoding="utf-8") == "ok\n"
    shell_tcs = [
        tc for s in task.steps for tc in s.tool_calls if tc.tool_name == "shell"
    ]
    assert len(shell_tcs) == 1
    assert shell_tcs[0].status == "success"
    assert not shell_tcs[0].error


def test_shell_regular_file_named_dist_and_rel_ignore_filter(tmp_path: Path) -> None:
    from backend.services.changes_snapshot import is_ignored_shell_rel

    assert is_ignored_shell_rel(".git/config") is True
    assert is_ignored_shell_rel("nm-alias/a.js") is False
    assert is_ignored_shell_rel(".venv-notes.txt") is False
    assert is_ignored_shell_rel("dist") is False

    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, task = _run_task(
        tmp_path, [_shell_call("sh_dist", "printf 'file\\n' > dist")], ws
    )
    assert task.status.value == "INTERRUPTED"
    assert [f["path"] for f in tm.changes.read_round(task_id, 1)["files"]] == ["dist"]


def test_shell_symlink_into_ignored_dir_does_not_bypass_ignore(
    tmp_path: Path,
) -> None:
    import os

    from backend.services.changes_snapshot import is_ignored_shell_rel

    assert is_ignored_shell_rel(".git/config") is True
    assert is_ignored_shell_rel("node_modules/pkg/a.js") is True
    assert is_ignored_shell_rel("venv/lib/x.py") is True
    assert is_ignored_shell_rel(".venv314/lib/x.py") is True
    assert is_ignored_shell_rel("src/ok.py") is False

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "node_modules").mkdir()
    (ws / "node_modules" / "real.js").write_text("v1\n", encoding="utf-8")
    try:
        os.symlink(ws / "node_modules", ws / "nm-alias", target_is_directory=True)
        os.symlink(
            ws / "node_modules" / "real.js", ws / "alias.js", target_is_directory=False
        )
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable on this host: {exc}")

    store = ChangesStore(make_settings(tmp_path))
    recorder = ChangesRecorder(store, "t", ws)
    h = recorder.begin(1, "shell", {"command": "x"}, "sh_1")
    assert h is not None
    (ws / "node_modules" / "real.js").write_text("v2\n", encoding="utf-8")
    recorder.commit(h)

    assert store.read_round("t", 1)["total"] == 0


def test_shell_workspace_rename_does_not_fabricate_deletions(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    recorder = ChangesRecorder(store, "task-1", ws)

    # Case 1: previously captured edit stays intact when shell later moves ws.
    edit = recorder.begin(1, "edit", {"path": "a.txt"}, "ed_1")
    assert edit is not None
    (ws / "a.txt").write_text("ONE\ntwo\n", encoding="utf-8")
    recorder.commit(edit)
    captured_before = store.read_round("task-1", 1)
    detail_before = store.read_detail(
        "task-1", 1, store.read_round("task-1", 1)["files"][0]["index"]
    )

    h = recorder.begin(1, "shell", {"command": "mv"}, "sh_1")
    assert h is not None
    ws.rename(tmp_path / "moved")
    recorder.commit(h)
    store.finalize_round("task-1", 1, tmp_path / "ws")

    assert store.read_round("task-1", 1) == captured_before
    assert (
        store.read_detail("task-1", 1, captured_before["files"][0]["index"])
        == detail_before
    )

    # Case 2: uncaptured pre-existing file in a moved workspace is never
    # emitted as a mass "deleted".
    ws2 = tmp_path / "ws2"
    ws2.mkdir()
    (ws2 / "b.txt").write_text("b1\nb2\n", encoding="utf-8")
    rec2 = ChangesRecorder(store, "task-2", ws2)
    h2 = rec2.begin(1, "shell", {"command": "mv"}, "sh_2")
    assert h2 is not None
    ws2.rename(tmp_path / "moved2")
    rec2.commit(h2)
    store.finalize_round("task-2", 1, ws2)
    assert store.read_round("task-2", 1)["total"] == 0


def test_shell_unreadable_after_degrades_instead_of_deleting_or_dropping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "f.txt").write_text("old\n", encoding="utf-8")
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    recorder = ChangesRecorder(store, "task-1", ws)

    h = recorder.begin(1, "shell", {"command": "write"}, "sh_1")
    assert h is not None
    (ws / "f.txt").write_text("new\n", encoding="utf-8")
    (ws / "created.txt").write_text("created\n", encoding="utf-8")

    real_read = Path.read_bytes

    def _locked_read(self: Path) -> bytes:
        if self.name in ("f.txt", "created.txt"):
            raise OSError("simulated lock / permission error")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", _locked_read)
    recorder.commit(h)
    monkeypatch.undo()

    summary = store.read_round("task-1", 1)
    by_path = {f["path"]: f for f in summary["files"]}
    assert set(by_path) == {"created.txt", "f.txt"}
    assert by_path["f.txt"]["status"] == "modified"
    assert by_path["created.txt"]["status"] == "added"
    assert by_path["f.txt"]["oversized"] is True
    assert by_path["created.txt"]["oversized"] is True

    # Readable again by round end: status stays modified and sticky oversized
    # keeps it degraded (no diff body), per spec §5.1 item 3.
    store.finalize_round("task-1", 1, ws)
    finalized = {f["path"]: f for f in store.read_round("task-1", 1)["files"]}
    assert finalized["f.txt"]["status"] == "modified"
    assert finalized["f.txt"]["oversized"] is True


def test_shell_timeout_still_records_partial_disk_changes(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings, tm, task_id, task = _run_task(
        tmp_path,
        [
            {
                "id": "sh_to",
                "name": "shell",
                "arguments": {
                    "command": "printf 'slow\\n' > slow.txt; sleep 5",
                    "shell": "bash",
                    "timeout": 1,
                },
            }
        ],
        ws,
    )
    assert task.status.value == "INTERRUPTED"
    assert (ws / "slow.txt").is_file()
    shell_tcs = [
        tc for s in task.steps for tc in s.tool_calls if tc.tool_name == "shell"
    ]
    assert len(shell_tcs) == 1
    assert shell_tcs[0].status == "failed"
    assert "command timed out after 1s" in (shell_tcs[0].error or "")
    summary = tm.changes.read_round(task_id, 1)
    assert [f["path"] for f in summary["files"]] == ["slow.txt"]
    assert summary["files"][0]["status"] == "added"


def test_shell_python_exception_still_records_disk_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract 4: entered tool.run counts as executed even if it raises."""
    from backend.core.tools.shell import ShellTool

    ws = tmp_path / "ws"
    ws.mkdir()

    def _explode(self: Any, **kwargs: Any) -> Any:
        (ws / "crashed.txt").write_text("partial\n", encoding="utf-8")
        raise RuntimeError("tool crashed without returning a result")

    monkeypatch.setattr(ShellTool, "run", _explode)
    settings, tm, task_id, task = _run_task(
        tmp_path, [_shell_call("sh_boom", "ignored")], ws
    )
    assert task.status.value == "INTERRUPTED"
    shell_tcs = [
        tc for s in task.steps for tc in s.tool_calls if tc.tool_name == "shell"
    ]
    assert len(shell_tcs) == 1 and shell_tcs[0].status == "failed"
    assert "tool crashed" in (shell_tcs[0].error or "")
    summary = tm.changes.read_round(task_id, 1)
    assert summary["total"] == 1
    assert summary["files"][0]["path"] == "crashed.txt"
    assert summary["files"][0]["status"] == "added"


def test_second_shell_missing_before_bytes_reuses_stored_first_touch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "z.txt").write_text("old\n", encoding="utf-8")
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    recorder = ChangesRecorder(store, "task-1", ws)

    h1 = recorder.begin(1, "shell", {"command": "1"}, "sh_1")
    assert h1 is not None
    (ws / "z.txt").write_text("new\n", encoding="utf-8")
    recorder.commit(h1)
    first_summary = store.read_round("task-1", 1)
    assert first_summary["total"] == 1
    assert first_summary["files"][0]["oversized"] is False

    real_read = Path.read_bytes
    state = {"fail": False}

    def _maybe_fail(self: Path) -> bytes:
        if state["fail"] and self.name == "z.txt":
            raise OSError("transient pre-snapshot read lock")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", _maybe_fail)
    state["fail"] = True
    h2 = recorder.begin(1, "shell", {"command": "2"}, "sh_2")
    state["fail"] = False
    assert isinstance(h2, PendingShellCapture) and "z.txt" in h2.signatures
    assert "z.txt" not in h2.before_bytes
    (ws / "z.txt").write_text("v3\n", encoding="utf-8")
    recorder.commit(h2)

    summary = store.read_round("task-1", 1)
    assert summary["total"] == 1
    entry = summary["files"][0]
    assert entry["status"] == "modified"
    assert entry["oversized"] is False
    detail = store.read_detail("task-1", 1, entry["index"])
    assert detail is not None
    flat = [line for hunk in detail["hunks"] for line in hunk["lines"]]
    assert "-old" in flat and "+v3" in flat and "-new" not in flat

    rec_dir = (
        settings.changes_path / "task-1" / "1" / str(entry["index"])
    )
    assert (rec_dir / "before").read_text(encoding="utf-8") == "old\n"
    assert (rec_dir / "after").read_text(encoding="utf-8") == "v3\n"


def test_shell_incomplete_pre_walk_skips_unseen_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.services import changes_snapshot

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "missed.txt").write_text("before\n", encoding="utf-8")
    (ws / "keep.txt").write_text("a\n", encoding="utf-8")
    settings = make_settings(tmp_path)
    store = ChangesStore(settings)
    recorder = ChangesRecorder(store, "task-1", ws)

    real_collect = changes_snapshot._collect_shell_files
    state = {"incomplete": False}

    def _collect(root: Path):
        collected, complete = real_collect(root)
        if state["incomplete"]:
            collected.pop("missed.txt", None)
            return collected, False
        return collected, complete

    monkeypatch.setattr(changes_snapshot, "_collect_shell_files", _collect)
    state["incomplete"] = True
    h = recorder.begin(1, "shell", {"command": "x"}, "sh_1")
    state["incomplete"] = False
    assert isinstance(h, PendingShellCapture) and h.pre_complete is False
    assert "missed.txt" not in h.signatures and "keep.txt" in h.signatures

    (ws / "missed.txt").write_text("after\n", encoding="utf-8")
    (ws / "brand_new.txt").write_text("new\n", encoding="utf-8")
    (ws / "keep.txt").write_text("b\n", encoding="utf-8")
    recorder.commit(h)

    summary = store.read_round("task-1", 1)
    assert [f["path"] for f in summary["files"]] == ["keep.txt"]


def test_shell_binary_change_and_oversized_delete(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "bin.dat").write_bytes(b"a\x00b\n")
    (ws / "huge.txt").write_bytes(b"h" * 64)
    settings = make_settings(tmp_path)
    store = ChangesStore(settings, max_file_bytes=8)
    recorder = ChangesRecorder(store, "task-1", ws)

    h = recorder.begin(1, "shell", {"command": "x"}, "sh_1")
    assert h is not None
    (ws / "bin.dat").write_bytes(b"c\x00d\n")
    (ws / "huge.txt").unlink()
    recorder.commit(h)

    summary = store.read_round("task-1", 1)
    by_path = {f["path"]: f for f in summary["files"]}
    assert by_path["bin.dat"]["binary"] is True
    assert by_path["huge.txt"]["status"] == "deleted"
    assert by_path["huge.txt"]["oversized"] is True
    detail_bin = store.read_detail("task-1", 1, by_path["bin.dat"]["index"])
    detail_del = store.read_detail("task-1", 1, by_path["huge.txt"]["index"])
    assert detail_bin is not None and detail_bin["hunks"] == []
    assert detail_del is not None and detail_del["hunks"] == []


def test_plan_mode_shell_refusal_is_not_recorded(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    settings = make_settings(tmp_path)
    mock = MockLLMClient(tool_calls=[_shell_call("sh_plan", "printf 'x\\n' > p.txt")], final_answer="plan")
    tm = make_manager(settings, mock)
    task_id = tm.create_task("plan", "plan only", mode="plan", workspace=str(ws))
    task = _wait(tm, task_id)
    assert task is not None and task.status.value == "INTERRUPTED"
    assert tm.changes.read_round(task_id, 1)["total"] == 0
    assert not (ws / "p.txt").exists()
