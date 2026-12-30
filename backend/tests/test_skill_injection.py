"""#404: explicit one-round skill injection at public API/runtime seams."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, List

import pytest
from fastapi.testclient import TestClient

from backend.core.agent import skill_injection
from backend.core.llm.client import LLMResponse, MockLLMClient
from backend.main import app
from backend.services.auth import TokenIssuer
from backend.tests.conftest import make_manager, make_settings


class CapturingLLM(MockLLMClient):
    def __init__(self) -> None:
        super().__init__(final_answer="ok")
        self.calls: List[List[dict[str, Any]]] = []

    def _complete(self, messages, tools=None, *, session_id="", **kwargs):
        self.calls.append([dict(message) for message in messages])
        return LLMResponse(content="ok")


def _skill(root: Path, name: str, body: str, *, dir_name: str | None = None) -> None:
    path = root / ".agents" / "skills" / (dir_name or name) / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\nname: {name}\ndescription: test\n---\n{body}\n", encoding="utf-8"
    )


def _wait(tm, task_id: str):
    deadline = time.time() + 15
    while time.time() < deadline:
        task = tm.get_task(task_id)
        if task is not None and task.status.value in ("INTERRUPTED", "FAILED"):
            return task
        time.sleep(0.02)
    raise AssertionError("task did not park")


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: root))
    return root


def _client(tmp_path, *, checkpoint=False, packages=None, auth=False):
    settings = make_settings(
        tmp_path, checkpoint_enabled=checkpoint, auth_enabled=auth,
        auth_token="secret" if auth else "",
    )
    llm = CapturingLLM()
    tm = make_manager(settings, llm, packages=packages)
    client = TestClient(app, base_url="http://localhost")
    client.__enter__()
    client.app.state.settings = settings
    client.app.state.task_manager = tm
    if auth:
        client.app.state.auth = TokenIssuer(settings.auth_token, settings.auth_token_ttl_sec)
    return client, tm, llm


def test_create_injects_ordered_both_layers_without_frontmatter(home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _skill(home, "shared", "HOME")
    _skill(workspace, "shared", "WORKSPACE")
    _skill(workspace, "second", "SECOND")
    client, tm, llm = _client(tmp_path)
    try:
        response = client.post("/api/tasks", json={
            "input": "original words", "workspace": str(workspace),
            "skills": ["second", "shared", "second"],
        })
        assert response.status_code == 200
        task = _wait(tm, response.json()["data"]["task_id"])
    finally:
        client.__exit__(None, None, None)

    content = [m for m in llm.calls[0] if m["role"] == "user"][-1]["content"]
    assert content.startswith('<skill name="second" layer="workspace">SECOND</skill>')
    assert '<skill name="shared" layer="home">HOME</skill>' in content
    shared = content[content.index('<skill name="shared"'):]
    assert shared.index('layer="home"') < shared.index('layer="workspace"')
    assert content.endswith("\n\noriginal words")
    assert "description:" not in content
    assert task.conversation[0].content == "original words"
    assert task.conversation[0].skills == ["second", "shared"]


def test_unknown_create_is_400_without_path_leak(home, tmp_path):
    client, _tm, _llm = _client(tmp_path)
    try:
        response = client.post("/api/tasks", json={"input": "x", "skills": ["missing"]})
    finally:
        client.__exit__(None, None, None)
    assert response.status_code == 400
    assert "missing" in response.json()["detail"]
    assert str(home) not in json.dumps(response.json())


def test_frontmatter_name_not_directory_name_selects_skill(home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _skill(home, "keepme", "HOME", dir_name="keep")
    broken = workspace / ".agents" / "skills" / "keepme" / "SKILL.md"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"not frontmatter")
    client, tm, llm = _client(tmp_path)
    try:
        response = client.post("/api/tasks", json={
            "input": "go", "workspace": str(workspace), "skills": ["keepme"],
        })
        assert response.status_code == 200
        _wait(tm, response.json()["data"]["task_id"])
    finally:
        client.__exit__(None, None, None)
    content = [m["content"] for m in llm.calls[0] if m["role"] == "user"][-1]
    assert content == '<skill name="keepme" layer="home">HOME</skill>\n\ngo'


def test_unselected_broken_directory_is_ignored(home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _skill(home, "good", "GOOD")
    broken = workspace / ".agents" / "skills" / "broken" / "SKILL.md"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"\xff")
    client, _tm, _llm = _client(tmp_path)
    try:
        response = client.post("/api/tasks", json={
            "input": "go", "workspace": str(workspace), "skills": ["good"],
        })
    finally:
        client.__exit__(None, None, None)
    assert response.status_code == 200


def test_skill_disappearing_after_discovery_is_400(home, tmp_path, monkeypatch):
    _skill(home, "gone", "BODY")
    monkeypatch.setattr(skill_injection, "read_skill_text", lambda _path: None)
    with pytest.raises(ValueError, match="^unknown skill: gone$"):
        skill_injection.resolve_skill_injection(["gone"], home, home)


def test_selected_name_without_readable_layer_is_400(home, tmp_path):
    broken = home / ".agents" / "skills" / "gone" / "SKILL.md"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"\xff")
    client, _tm, _llm = _client(tmp_path)
    try:
        response = client.post("/api/tasks", json={"input": "go", "skills": ["gone"]})
    finally:
        client.__exit__(None, None, None)
    assert response.status_code == 400
    assert response.json()["detail"] == "unknown skill: gone"
    assert str(home) not in json.dumps(response.json())


def test_continue_once_then_plain_and_resume_keeps_injection(home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _skill(workspace, "once", "BODY")
    client, tm, llm = _client(tmp_path, checkpoint=True)
    try:
        created = client.post("/api/tasks", json={"input": "first", "workspace": str(workspace)})
        task_id = created.json()["data"]["task_id"]
        assert _wait(tm, task_id).status.value == "INTERRUPTED"
        assert client.post(f"/api/tasks/{task_id}/messages", json={
            "input": "second", "skills": ["once"],
        }).status_code == 200
        task = _wait(tm, task_id)
        assert task.conversation[-2].skills == ["once"]
        assert client.post(f"/api/tasks/{task_id}/messages", json={"input": "third"}).status_code == 200
        task = _wait(tm, task_id)
        assert task.conversation[-2].skills == []
        assert client.post(f"/api/tasks/{task_id}/resume").status_code == 200
        _wait(tm, task_id)
    finally:
        client.__exit__(None, None, None)

    users = [[m["content"] for m in call if m["role"] == "user"] for call in llm.calls]
    assert not any("<skill" in text for text in users[0])
    second = [text for text in users[1] if "second" in text][-1]
    assert second.startswith('<skill name="once" layer="workspace">BODY</skill>')
    third = [text for text in users[2] if "third" in text][-1]
    assert third.endswith("third") and "<skill" not in third
    resumed = [text for text in users[3] if "second" in text]
    assert resumed and "<skill" in resumed[-1]


def test_resume_keeps_skill_audit_and_does_not_log_again(home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _skill(workspace, "once", "BODY")
    client, tm, llm = _client(tmp_path, checkpoint=True)
    task_id = ""
    try:
        created = client.post("/api/tasks", json={
            "input": "first", "workspace": str(workspace), "skills": ["once"],
        })
        task_id = created.json()["data"]["task_id"]
        assert _wait(tm, task_id).status.value == "INTERRUPTED"
        original = tm._checkpointer.get_tuple(tm._thread_config(task_id))
        audit = original.checkpoint["channel_values"]["skill_injections"]
        assert [item["name"] for item in audit] == ["once"]
        assert client.post(f"/api/tasks/{task_id}/resume").status_code == 200
        assert _wait(tm, task_id).status.value == "INTERRUPTED"
        resumed = tm._checkpointer.get_tuple(tm._thread_config(task_id))
        assert resumed.checkpoint["channel_values"]["skill_injections"] == audit
    finally:
        client.__exit__(None, None, None)

    users = [[m["content"] for m in call if m["role"] == "user"] for call in llm.calls]
    assert '<skill name="once" layer="workspace">BODY</skill>' in users[0][-1]
    assert '<skill name="once" layer="workspace">BODY</skill>' in users[1][-1]
    events = [json.loads(line) for line in Path(tm._trace.file_path(task_id)).read_text(encoding="utf-8").splitlines()]
    assert len([event for event in events if event["type"] == "skills_injected"]) == 1


def test_unreadable_same_name_workspace_layer_is_skipped(home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _skill(home, "shared", "HOME")
    broken = workspace / ".agents" / "skills" / "shared" / "SKILL.md"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"---\nname: shared\n---\n\xff")
    client, tm, llm = _client(tmp_path)
    try:
        response = client.post("/api/tasks", json={
            "input": "go", "workspace": str(workspace), "skills": ["shared"],
        })
        assert response.status_code == 200
        _wait(tm, response.json()["data"]["task_id"])
    finally:
        client.__exit__(None, None, None)
    content = [m["content"] for m in llm.calls[0] if m["role"] == "user"][-1]
    assert content == '<skill name="shared" layer="home">HOME</skill>\n\ngo'


def test_unknown_continue_is_400_and_package_off_ignores(home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    client, tm, _llm = _client(tmp_path, checkpoint=True)
    try:
        task_id = client.post("/api/tasks", json={
            "input": "first", "workspace": str(workspace),
        }).json()["data"]["task_id"]
        _wait(tm, task_id)
        response = client.post(f"/api/tasks/{task_id}/messages", json={
            "input": "second", "skills": ["deleted"],
        })
        assert response.status_code == 400
        assert len(tm.get_task(task_id).conversation) == 2
        assert tm.get_task(task_id).conversation[0].content == "first"
    finally:
        client.__exit__(None, None, None)

    client, tm, llm = _client(tmp_path / "off", checkpoint=True, packages=frozenset({"files"}))
    try:
        response = client.post("/api/tasks", json={"input": "plain", "skills": ["missing"]})
        assert response.status_code == 200
        _wait(tm, response.json()["data"]["task_id"])
    finally:
        client.__exit__(None, None, None)
    assert [m["content"] for m in llm.calls[0] if m["role"] == "user"] == ["plain"]


def test_utf8_truncation_trace_and_checkpoint_audit(home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    body = "界" * 3000
    _skill(workspace, "large", body)
    client, tm, _llm = _client(tmp_path, checkpoint=True)
    task_id = ""
    try:
        task_id = client.post("/api/tasks", json={
            "input": "go", "workspace": str(workspace), "skills": ["large"],
        }).json()["data"]["task_id"]
        assert _wait(tm, task_id).status.value == "INTERRUPTED"
        saved = tm._checkpointer.get_tuple(tm._thread_config(task_id))
        state = saved.checkpoint["channel_values"]
    finally:
        client.__exit__(None, None, None)

    content = state["messages"][0]["content"]
    prefix = '<skill name="large" layer="workspace">'
    assert content.startswith(prefix)
    assert "[truncated: 仅保留前 8192 字节]" in content
    assert "\ufffd" not in content
    kept = content[len(prefix):].split("\n[truncated:", 1)[0].encode("utf-8")
    assert len(kept) == 8190  # 2730 complete 3-byte code points plus a newline; no half character.
    audit = state["skill_injections"]
    assert audit == [{
        "name": "large", "layer": "workspace", "bytes": len(kept),
        "truncated": True, "content_hash": hashlib.sha256(kept).hexdigest(),
    }]
    events = [json.loads(line) for line in Path(tm._trace.file_path(task_id)).read_text(encoding="utf-8").splitlines()]
    injected = [event for event in events if event["type"] == "skills_injected"]
    assert len(injected) == 1
    assert injected[0]["data"]["skills"] == audit
    assert prefix in injected[0]["data"]["content"]


def test_send_requires_auth(home, tmp_path):
    client, _tm, _llm = _client(tmp_path, auth=True)
    try:
        response = client.post("/api/tasks", json={"input": "x", "skills": []})
        assert response.status_code == 401
    finally:
        client.__exit__(None, None, None)
