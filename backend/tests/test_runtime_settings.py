"""#364b: data/runtime.json store, API and effective max_steps wiring."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.schemas import ChatTurn, Task
from backend.main import app
from backend.services.runtime_settings import (
    RUNTIME_FILE_NAME,
    RuntimeSettingsError,
    RuntimeSettingsStore,
    RuntimeSettingsWriteError,
)
from backend.tests.conftest import make_manager, make_settings


def _path(settings) -> Path:
    return settings.data_path / RUNTIME_FILE_NAME


def _write(settings, payload) -> Path:
    path = _path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    return path


def _task(settings) -> Task:
    return Task(
        id="runtime-task",
        workspace=str(settings.artifacts_path),
        conversation=[ChatTurn(role="user", content="hi")],
    )


# ── store ────────────────────────────────────────────────────────────────
def test_missing_file_uses_env_without_creating_a_file(tmp_path):
    settings = make_settings(tmp_path, max_steps=7)
    store = RuntimeSettingsStore(settings)

    assert store.max_steps == 7
    assert store.source == "env"
    assert store.snapshot().exists is False
    assert not _path(settings).exists()


def test_file_overrides_env_and_survives_reload(tmp_path):
    settings = make_settings(tmp_path, max_steps=50)
    _write(settings, {"schema_version": 1, "max_steps": 23})

    first = RuntimeSettingsStore(settings)
    second = RuntimeSettingsStore(settings)

    assert first.max_steps == second.max_steps == 23
    assert first.source == second.source == "file"


@pytest.mark.parametrize(
    "payload",
    [
        "{not json",
        "[]",
        {"schema_version": 1},
        {"schema_version": 1, "max_steps": 0},
        {"schema_version": 1, "max_steps": -1},
        {"schema_version": 1, "max_steps": True},
        {"schema_version": 1, "max_steps": "23"},
        {"schema_version": 99, "max_steps": 23},
    ],
)
def test_invalid_file_is_a_readable_error_and_is_not_rewritten(tmp_path, payload):
    settings = make_settings(tmp_path)
    path = _write(settings, payload)
    before = path.read_bytes()

    with pytest.raises(RuntimeSettingsError) as excinfo:
        RuntimeSettingsStore(settings)

    message = str(excinfo.value)
    assert str(path) in message
    assert "修法" in message
    assert path.read_bytes() == before


def test_non_utf8_file_is_a_readable_error(tmp_path):
    settings = make_settings(tmp_path)
    path = _path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"schema_version": 1, "max_steps": 2}\xff')

    with pytest.raises(RuntimeSettingsError, match="UTF-8"):
        RuntimeSettingsStore(settings)


def test_save_is_atomic_and_updates_source(tmp_path):
    settings = make_settings(tmp_path, max_steps=50)
    store = RuntimeSettingsStore(settings)

    saved = store.save(30)

    assert saved.max_steps == 30
    assert saved.source == "file"
    assert json.loads(_path(settings).read_text(encoding="utf-8")) == {
        "schema_version": 1,
        "max_steps": 30,
    }
    assert RuntimeSettingsStore(settings).max_steps == 30


def test_invalid_save_never_touches_the_existing_file(tmp_path):
    settings = make_settings(tmp_path)
    old = _write(settings, {"schema_version": 1, "max_steps": 2})
    store = RuntimeSettingsStore(settings)

    with pytest.raises(RuntimeSettingsError):
        store.save(0)

    assert old.read_text(encoding="utf-8").find('"max_steps": 2') >= 0


def test_write_failure_keeps_the_old_file(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    old = _write(settings, {"schema_version": 1, "max_steps": 2})
    before = old.read_bytes()
    store = RuntimeSettingsStore(settings)

    def boom(*_args, **_kwargs):
        raise PermissionError("held")

    monkeypatch.setattr("backend.services.runtime_settings.os.replace", boom)
    with pytest.raises(RuntimeSettingsWriteError, match="旧文件未被修改"):
        store.save(30)

    assert old.read_bytes() == before
    assert store.max_steps == 2


# ── effective runtime wiring ─────────────────────────────────────────────
def test_effective_value_drives_runtime_config_and_subagent(tmp_path):
    settings = make_settings(tmp_path, max_steps=50)
    tm = make_manager(settings)
    tm.save_runtime_max_steps(2)

    task = _task(settings)
    runtime = tm._build_runtime(task)

    assert runtime.max_steps == 2
    assert tm._thread_config(task.id)["recursion_limit"] == 2 * 8 + 20
    assert tm.effective_max_steps == 2
    assert tm._subagent is not None
    assert tm._subagent._effective_max_steps() == 2


def test_running_runtime_keeps_its_value_and_next_runtime_uses_new_value(tmp_path):
    settings = make_settings(tmp_path, max_steps=50)
    tm = make_manager(settings)
    task = _task(settings)

    before = tm._build_runtime(task)
    tm.save_runtime_max_steps(2)
    after = tm._build_runtime(task)

    assert before.max_steps == 50
    assert after.max_steps == 2
    assert tm._thread_config(task.id)["recursion_limit"] == 36


# ── API ──────────────────────────────────────────────────────────────────
@pytest.fixture
def client(tmp_path):
    settings = make_settings(tmp_path, max_steps=50)
    tm = make_manager(settings)
    with TestClient(app, base_url="http://localhost") as test_client:
        test_client.app.state.settings = settings
        test_client.app.state.event_bus = tm.event_bus
        test_client.app.state.persistence = tm.persistence
        test_client.app.state.task_manager = tm
        yield test_client, settings, tm


def test_api_get_shows_effective_value_and_source(client):
    test_client, _settings, _tm = client

    response = test_client.get("/api/runtime-settings")

    assert response.status_code == 200
    assert response.json()["data"] == {"max_steps": 50, "source": "env"}


def test_api_put_persists_and_get_returns_file_source(client):
    test_client, settings, _tm = client

    response = test_client.put("/api/runtime-settings", json={"max_steps": 23})

    assert response.status_code == 200
    assert response.json()["data"] == {"max_steps": 23, "source": "file"}
    assert json.loads(_path(settings).read_text(encoding="utf-8"))["max_steps"] == 23
    assert test_client.get("/api/runtime-settings").json()["data"] == {
        "max_steps": 23,
        "source": "file",
    }


def test_api_rejects_zero_without_touching_the_file(client):
    test_client, settings, _tm = client
    old = _write(settings, {"schema_version": 1, "max_steps": 2})
    before = old.read_bytes()

    response = test_client.put("/api/runtime-settings", json={"max_steps": 0})

    assert response.status_code == 422
    assert old.read_bytes() == before


def test_api_write_failure_is_500(client, monkeypatch):
    test_client, _settings, tm = client

    def boom(_value):
        raise RuntimeSettingsWriteError("disk full")

    monkeypatch.setattr(tm, "save_runtime_max_steps", boom)

    response = test_client.put("/api/runtime-settings", json={"max_steps": 3})

    assert response.status_code == 500
    assert "disk full" in response.json()["detail"]
