"""#364b: data/runtime.json store, API and effective max_steps wiring."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.api.schemas import ChatTurn, Task
from backend.core.agent.nodes import AgentRuntime
from backend.core.agent.state import AgentState, initial_agent_state
from backend.core.agent.subagent import SubTaskSpec
from backend.core.llm.client import LLMResponse, MockLLMClient
from backend.main import app
from backend.services.runtime_settings import (
    RUNTIME_FILE_NAME,
    RuntimeSettingsError,
    RuntimeSettingsStore,
    RuntimeSettingsWriteError,
    derive_context_budget,
)
from backend.tests.conftest import make_agent_host, make_manager, make_settings


class _LoopingWriteLLM(MockLLMClient):
    """Always asks for another write; only the child's max_steps can stop it."""

    def __init__(self) -> None:
        super().__init__(plan=["p"], final_answer="never reached")
        self.calls = 0

    def complete(self, messages, tools=None, **kwargs):
        self.calls += 1
        return LLMResponse(
            content="",
            tool_calls=[
                {
                    "id": f"c{self.calls}",
                    "name": "write",
                    "arguments": {
                        "path": f"sub_{self.calls}.txt",
                        "content": "x",
                    },
                }
            ],
        )


class _LongContentWriteLLM(MockLLMClient):
    """One long assistant turn + a write, then a final answer.

    The long content gives the context compressor something it can shrink in
    the subagent's second build, so the child publishes a compression event.
    """

    def __init__(self) -> None:
        super().__init__(plan=["p"], final_answer="done")
        self.calls = 0

    def complete(self, messages, tools=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(
                content="z" * 5000,
                tool_calls=[
                    {
                        "id": "long-write",
                        "name": "write",
                        "arguments": {"path": "long.txt", "content": "x"},
                    }
                ],
            )
        return LLMResponse(content="done")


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


# ── 362c: pure derivation ────────────────────────────────────────────────
def test_derive_context_budget_matches_frontend_shared_vectors():
    fixture = (
        Path(__file__).parent / "fixtures" / "window_safe_budget.json"
    )
    vectors = json.loads(fixture.read_text(encoding="utf-8"))
    for vector in vectors:
        assert derive_context_budget(vector["window"], None, None, 32000) == (
            vector["safe"],
            "model",
        )


def test_derive_context_budget_model_and_default():
    """362c-AC1: known window -> floor(0.8 * window); unknown -> default."""
    assert derive_context_budget(200000, None, None, 32000) == (160000, "model")
    assert derive_context_budget(None, None, None, 32000) == (32000, "default")


def test_derive_context_budget_override_and_env_win():
    """362c-AC2: file > env > model > default."""
    assert derive_context_budget(200000, 64000, None, 32000) == (64000, "file")
    assert derive_context_budget(200000, None, 80000, 32000) == (80000, "env")
    assert derive_context_budget(200000, 64000, 80000, 32000) == (64000, "file")


def test_derive_context_budget_small_window_has_floor_one():
    """362c scope: a tiny window must not be rounded up to 32000."""
    assert derive_context_budget(1, None, None, 32000) == (1, "model")
    assert derive_context_budget(125, None, None, 32000) == (100, "model")


# ── store ────────────────────────────────────────────────────────────────
def test_missing_file_uses_env_without_creating_a_file(tmp_path):
    settings = make_settings(tmp_path, max_steps=7, context_token_budget=64000)
    store = RuntimeSettingsStore(settings)

    assert store.max_steps == 7
    assert store.source == "env"
    assert store.snapshot().exists is False
    assert store.snapshot().context_token_budget_override is None
    assert store.snapshot().context_token_budget == 64000
    assert store.snapshot().context_token_budget_source == "env"
    assert store.snapshot().context_compress_strategy == "truncate"
    assert store.snapshot().context_compress_strategy_source == "default"
    assert not _path(settings).exists()


def test_missing_file_without_env_uses_default_context_budget(tmp_path):
    settings = make_settings(tmp_path)
    store = RuntimeSettingsStore(settings)

    assert store.snapshot().context_token_budget == 32000
    assert store.snapshot().context_token_budget_override is None
    assert store.snapshot().context_token_budget_source == "default"
    assert not _path(settings).exists()


def test_file_overrides_env_and_survives_reload(tmp_path):
    settings = make_settings(tmp_path, max_steps=50)
    _write(settings, {"schema_version": 1, "max_steps": 23})

    first = RuntimeSettingsStore(settings)
    second = RuntimeSettingsStore(settings)

    assert first.max_steps == second.max_steps == 23
    assert first.source == second.source == "file"
    assert first.snapshot().context_token_budget_override is None
    assert first.snapshot().context_token_budget_source == "default"
    assert first.snapshot().context_compress_strategy == "truncate"
    assert first.snapshot().context_compress_strategy_source == "default"


def test_v1_file_loads_without_being_rewritten(tmp_path):
    """362b-AC1/AC6: reading a v1 file must not migrate or touch it."""
    settings = make_settings(tmp_path, context_token_budget=64000)
    path = _write(settings, {"schema_version": 1, "max_steps": 7})
    before = path.read_bytes()
    before_mtime = path.stat().st_mtime_ns

    store = RuntimeSettingsStore(settings)

    assert store.max_steps == 7
    assert store.source == "file"
    assert store.snapshot().context_token_budget_override is None
    assert store.snapshot().context_token_budget == 64000
    assert store.snapshot().context_token_budget_source == "env"
    assert store.snapshot().context_compress_strategy == "truncate"
    assert store.snapshot().context_compress_strategy_source == "default"
    assert path.read_bytes() == before
    assert path.stat().st_mtime_ns == before_mtime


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
        {"schema_version": 2},
        {"schema_version": 2, "max_steps": 23, "context_token_budget_override": 0},
        {"schema_version": 2, "max_steps": 23, "context_token_budget_override": -1},
        {"schema_version": 2, "max_steps": 23, "context_token_budget_override": True},
        {"schema_version": 2, "max_steps": 23, "context_token_budget_override": "64000"},
        {"schema_version": 3, "max_steps": 23},
        {
            "schema_version": 3,
            "max_steps": 23,
            "context_token_budget_override": None,
            "context_compress_strategy": "bogus",
        },
        {
            "schema_version": 3,
            "max_steps": 23,
            "context_token_budget_override": None,
            "context_compress_strategy": None,
        },
        {
            "schema_version": 3,
            "max_steps": 23,
            "context_token_budget_override": None,
            "context_compress_strategy": 1,
        },
        {
            "schema_version": 3,
            "max_steps": 23,
            "context_token_budget_override": None,
            "context_compress_strategy": True,
        },
        {"schema_version": 4, "max_steps": 23},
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
        "schema_version": 3,
        "max_steps": 30,
        "context_token_budget_override": None,
        "context_compress_strategy": "truncate",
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


def test_first_explicit_save_writes_v3_and_preserves_both_fields(tmp_path):
    """362b-AC6 / #394: first save is v3 and round-trips all fields."""
    settings = make_settings(tmp_path, max_steps=50, context_token_budget=64000)
    store = RuntimeSettingsStore(settings)

    saved = store.save(
        context_token_budget_override=80000,
        override_provided=True,
    )

    assert saved.max_steps == 50  # the effective value at save time
    assert saved.source == "file"
    assert saved.context_token_budget_override == 80000
    assert saved.context_token_budget == 80000
    assert saved.context_token_budget_source == "file"
    payload = json.loads(_path(settings).read_text(encoding="utf-8"))
    assert payload == {
        "schema_version": 3,
        "max_steps": 50,
        "context_token_budget_override": 80000,
        "context_compress_strategy": "truncate",
    }

    reloaded = RuntimeSettingsStore(settings).snapshot()
    assert reloaded.max_steps == 50
    assert reloaded.context_token_budget_override == 80000
    assert reloaded.context_token_budget == 80000
    assert reloaded.context_token_budget_source == "file"
    assert reloaded.context_compress_strategy == "truncate"
    assert reloaded.context_compress_strategy_source == "file"


def test_file_override_wins_and_null_clears_it(tmp_path):
    """362b-AC3: file > env, and an explicit null returns to env."""
    settings = make_settings(tmp_path, context_token_budget=64000)
    path = _write(
        settings,
        {
            "schema_version": 2,
            "max_steps": 15,
            "context_token_budget_override": 80000,
        },
    )
    store = RuntimeSettingsStore(settings)

    assert store.snapshot().context_token_budget == 80000
    assert store.snapshot().context_token_budget_override == 80000
    assert store.snapshot().context_token_budget_source == "file"

    cleared = store.save(context_token_budget_override=None, override_provided=True)

    assert cleared.context_token_budget == 64000
    assert cleared.context_token_budget_override is None
    assert cleared.context_token_budget_source == "env"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "schema_version": 3,
        "max_steps": 15,
        "context_token_budget_override": None,
        "context_compress_strategy": "truncate",
    }


def test_compress_strategy_defaults_to_truncate_and_reads_env(tmp_path):
    """#394: no file -> default truncate; explicit env -> summarize/env."""
    default_settings = make_settings(tmp_path / "default")
    assert RuntimeSettingsStore(default_settings).snapshot().context_compress_strategy == (
        "truncate"
    )
    assert (
        RuntimeSettingsStore(default_settings).snapshot().context_compress_strategy_source
        == "default"
    )

    env_settings = make_settings(
        tmp_path / "env", context_compress_strategy="summarize"
    )
    env_snapshot = RuntimeSettingsStore(env_settings).snapshot()
    assert env_snapshot.context_compress_strategy == "summarize"
    assert env_snapshot.context_compress_strategy_source == "env"


def test_compress_strategy_file_wins_persists_and_reloads(tmp_path):
    """#394: PUT strategy writes v3, file beats env, and survives reload."""
    settings = make_settings(
        tmp_path, context_compress_strategy="summarize"
    )
    store = RuntimeSettingsStore(settings)

    saved = store.save(
        context_compress_strategy="truncate", strategy_provided=True
    )

    assert saved.context_compress_strategy == "truncate"
    assert saved.context_compress_strategy_source == "file"
    payload = json.loads(_path(settings).read_text(encoding="utf-8"))
    assert payload == {
        "schema_version": 3,
        "max_steps": 50,
        "context_token_budget_override": None,
        "context_compress_strategy": "truncate",
    }
    reloaded = RuntimeSettingsStore(settings).snapshot()
    assert reloaded.context_compress_strategy == "truncate"
    assert reloaded.context_compress_strategy_source == "file"


def test_invalid_compress_strategy_save_never_touches_the_file(tmp_path):
    """#394: a bad strategy is a readable store error and keeps old bytes."""
    settings = make_settings(tmp_path)
    old = _write(
        settings,
        {
            "schema_version": 3,
            "max_steps": 2,
            "context_token_budget_override": None,
            "context_compress_strategy": "truncate",
        },
    )
    before = old.read_bytes()
    store = RuntimeSettingsStore(settings)

    with pytest.raises(RuntimeSettingsError, match="truncate 或 summarize"):
        store.save(context_compress_strategy="bogus", strategy_provided=True)

    assert old.read_bytes() == before
    assert store.snapshot().context_compress_strategy == "truncate"


def test_v2_file_reads_without_rewriting_and_uses_env_strategy(tmp_path):
    """#394: a legacy v2 file stays byte-identical and falls back to env."""
    settings = make_settings(
        tmp_path, context_compress_strategy="summarize"
    )
    path = _write(
        settings,
        {
            "schema_version": 2,
            "max_steps": 15,
            "context_token_budget_override": 80000,
        },
    )
    before = path.read_bytes()
    before_mtime = path.stat().st_mtime_ns

    snapshot = RuntimeSettingsStore(settings).snapshot()

    assert snapshot.max_steps == 15
    assert snapshot.context_token_budget_override == 80000
    assert snapshot.context_token_budget_source == "file"
    assert snapshot.context_compress_strategy == "summarize"
    assert snapshot.context_compress_strategy_source == "env"
    assert path.read_bytes() == before
    assert path.stat().st_mtime_ns == before_mtime


@pytest.mark.parametrize("legacy_schema", [None, 2])
def test_saving_max_steps_only_materializes_env_strategy_as_required_v3_field(
    tmp_path, legacy_schema
):
    """#394: strategy is a required v3 field, so a max_steps-only save writes
    the effective env strategy into v3 and flips its source env -> file."""
    settings = make_settings(tmp_path, context_compress_strategy="summarize")
    if legacy_schema == 2:
        _write(
            settings,
            {
                "schema_version": 2,
                "max_steps": 15,
                "context_token_budget_override": None,
            },
        )
    store = RuntimeSettingsStore(settings)
    before = store.snapshot()
    assert before.context_compress_strategy == "summarize"
    assert before.context_compress_strategy_source == "env"

    saved = store.save(23)

    assert saved.max_steps == 23
    assert saved.context_compress_strategy == "summarize"
    assert saved.context_compress_strategy_source == "file"
    payload = json.loads(_path(settings).read_text(encoding="utf-8"))
    assert payload == {
        "schema_version": 3,
        "max_steps": 23,
        "context_token_budget_override": None,
        "context_compress_strategy": "summarize",
    }
    reloaded = RuntimeSettingsStore(settings).snapshot()
    assert reloaded.context_compress_strategy == "summarize"
    assert reloaded.context_compress_strategy_source == "file"


def test_partial_saves_preserve_the_other_stored_field(tmp_path):
    """362b-AC5 / #394: max_steps, override and strategy survive each other."""
    settings = make_settings(tmp_path, max_steps=50, context_token_budget=64000)
    store = RuntimeSettingsStore(settings)

    store.save(context_token_budget_override=80000, override_provided=True)
    store.save(context_compress_strategy="summarize", strategy_provided=True)
    without_other_changes = store.save(23)
    assert without_other_changes.max_steps == 23
    assert without_other_changes.context_token_budget_override == 80000
    assert without_other_changes.context_compress_strategy == "summarize"

    only_override = store.save(
        context_token_budget_override=90000,
        override_provided=True,
    )
    assert only_override.max_steps == 23
    assert only_override.context_token_budget_override == 90000
    assert only_override.context_compress_strategy == "summarize"

    # Applies to a file that was persisted by a previous process too.
    reloaded = RuntimeSettingsStore(settings).snapshot()
    assert reloaded.max_steps == 23
    assert reloaded.context_token_budget_override == 90000
    assert reloaded.context_compress_strategy == "summarize"


def test_put_max_steps_does_not_turn_env_budget_into_an_override(tmp_path):
    """362b-AC4: saving only max_steps must not materialise env as file."""
    settings = make_settings(tmp_path, max_steps=50, context_token_budget=64000)
    store = RuntimeSettingsStore(settings)

    saved = store.save(23)

    assert saved.max_steps == 23
    assert saved.context_token_budget_override is None
    assert saved.context_token_budget == 64000
    assert saved.context_token_budget_source == "env"
    payload = json.loads(_path(settings).read_text(encoding="utf-8"))
    assert payload == {
        "schema_version": 3,
        "max_steps": 23,
        "context_token_budget_override": None,
        "context_compress_strategy": "truncate",
    }


def test_old_build_still_rejects_v3_without_rewriting_it(tmp_path, monkeypatch):
    """362b-AC7 extended by #394: a v2-only build fails fast on v3."""
    settings = make_settings(tmp_path)
    path = _write(
        settings,
        {
            "schema_version": 3,
            "max_steps": 15,
            "context_token_budget_override": 80000,
            "context_compress_strategy": "summarize",
        },
    )
    before = path.read_bytes()

    monkeypatch.setattr("backend.services.runtime_settings.SCHEMA_VERSION", 2)
    with pytest.raises(RuntimeSettingsError, match="schema_version"):
        RuntimeSettingsStore(settings)

    assert path.read_bytes() == before


# ── effective runtime wiring ─────────────────────────────────────────────
def test_effective_value_drives_runtime_config_and_subagent(tmp_path):
    settings = make_settings(tmp_path, max_steps=50)
    tm = make_manager(settings)
    tm.save_runtime_max_steps(2)

    task = _task(settings)
    runtime = tm._build_runtime(task)

    assert runtime.max_steps == 2
    assert tm._thread_config(task.id)["recursion_limit"] == 2 * 8 + 20
    assert tm.round_settings_for(task.id).max_steps == 2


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


def test_thread_config_uses_round_snapshot_not_live_value(tmp_path):
    """A save after _build_runtime but before invoke keeps this round's cap."""
    settings = make_settings(tmp_path, max_steps=50)
    tm = make_manager(settings)
    task = _task(settings)

    runtime = tm._build_runtime(task)
    tm.save_runtime_max_steps(2)

    # The running round's runtime and invocation config stay on the frozen 50.
    assert runtime.max_steps == 50
    assert tm._thread_config(task.id)["recursion_limit"] == 50 * 8 + 20

    # Only the next round rebuilds against the saved value.
    tm._build_runtime(task)
    assert tm._thread_config(task.id)["recursion_limit"] == 2 * 8 + 20


def test_current_round_closing_and_event_limit_use_the_frozen_value(tmp_path):
    """Mid-round save must not rewrite the closing text or event limit."""
    settings = make_settings(tmp_path, max_steps=50)
    tm = make_manager(settings)
    settings.artifacts_path.mkdir(parents=True, exist_ok=True)
    parent = _task(settings)
    assert tm.persistence.save_task(parent)

    tm.save_runtime_max_steps(5)
    parent_runtime = tm._build_runtime(parent)
    tm.save_runtime_max_steps(2)

    state = initial_agent_state(task_id=parent.id, user_input="loop")
    # Deliberately not equal to the frozen max: the event must not be derived
    # from a round_steps coincidence.
    state["round_steps"] = 6
    parent_runtime.finish(state)
    tm._finalize_terminal(parent, state)

    record = tm.get_task(parent.id)
    assert record is not None
    assert record.final_answer.startswith("未完成：")
    assert "5 步" in record.final_answer
    assert "2 步" not in record.final_answer
    interrupts = [
        event
        for event in tm.event_bus.replay(parent.id)
        if event["type"] == "task_interrupted"
    ]
    assert interrupts[-1]["data"]["limit"] == 5

    # A new parent round gets the new value.
    assert tm._build_runtime(parent).max_steps == 2


def test_subagent_uses_the_parent_round_snapshot_not_the_live_value(tmp_path):
    """A setting saved mid-round must not reach a later-spawned subagent."""
    settings = make_settings(tmp_path, max_steps=50)
    tm = make_manager(settings, _LoopingWriteLLM())
    settings.artifacts_path.mkdir(parents=True, exist_ok=True)
    parent = _task(settings)
    assert tm.persistence.save_task(parent)

    tm.save_runtime_max_steps(5)
    parent_runtime = tm._build_runtime(parent)
    assert parent_runtime.max_steps == 5

    # Same parent round: the global value changes, but the spawn must inherit
    # the parent round's frozen 5, not the new 2.
    tm.save_runtime_max_steps(2)
    assert tm._subagent is not None
    first = tm._subagent.run_subtask(
        SubTaskSpec(
            subtask_id="parent:sub:first",
            name="first",
            instruction="loop",
            parent_task_id=parent.id,
            round_no=1,
        )
    )
    assert first.tool_calls_executed == 5

    # Only the next parent round sees 2.
    next_runtime = tm._build_runtime(parent)
    assert next_runtime.max_steps == 2
    second = tm._subagent.run_subtask(
        SubTaskSpec(
            subtask_id="parent:sub:second",
            name="second",
            instruction="loop",
            parent_task_id=parent.id,
            round_no=2,
        )
    )
    assert second.tool_calls_executed == 2


def test_failed_runtime_build_leaves_no_partial_frozen_settings(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    tm = make_manager(settings)
    task = _task(settings)

    def boom(_task):
        raise RuntimeError("model pin failed")

    monkeypatch.setattr(tm, "_llm_for", boom)
    with pytest.raises(RuntimeError, match="model pin failed"):
        tm._build_runtime(task)

    assert task.id not in tm._round_settings
    monkeypatch.undo()
    assert tm.round_settings_for(task.id).max_steps == tm.runtime_settings.max_steps


def test_round_settings_lookup_and_thread_config_do_not_build_llm(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    tm = make_manager(settings)

    def forbidden(_task):
        raise RuntimeError("llm construction must not happen for pure settings")

    monkeypatch.setattr(tm, "_llm_for", forbidden)
    snapshot = tm.round_settings_for("non-running-task")
    config = tm._thread_config("non-running-task")

    assert snapshot.max_steps == tm.runtime_settings.max_steps
    assert config["configurable"]["thread_id"] == "non-running-task"


def test_subagent_uses_frozen_client_or_falls_back_without_touching_pure_lookup(tmp_path, monkeypatch):
    from dataclasses import replace

    from backend.core.agent.subagent import SubAgentExecutor, SubTaskSpec

    settings = make_settings(tmp_path)
    tm = make_manager(settings)
    task = _task(settings)

    runtime = tm._build_runtime(task)
    frozen = tm.round_settings_for(task.id)
    assert frozen.llm is runtime.llm

    calls: list[str] = []
    original = tm.llm_for_model_id
    monkeypatch.setattr(
        tm,
        "llm_for_model_id",
        lambda mid: (calls.append(mid), original(mid))[1],
    )
    spec = SubTaskSpec(
        subtask_id="sub-frozen", name="s", instruction="hi", parent_task_id=task.id
    )
    executor = SubAgentExecutor(tm, settings)

    assert executor.run_subtask(spec).status == "completed"
    assert calls == []

    tm._round_settings[task.id] = replace(frozen, llm=None)
    assert tm.round_settings_for(task.id).max_steps == frozen.max_steps
    assert executor.run_subtask(spec).status == "completed"
    assert calls == [frozen.model_id]


def test_context_budget_freezes_at_round_start(tmp_path):
    """362b-AC9: a mid-round save cannot change the running round."""
    settings = make_settings(tmp_path, context_token_budget=64000)
    tm = make_manager(settings)
    task = _task(settings)

    tm.save_runtime_settings(
        context_token_budget_override=80000, override_provided=True
    )
    before = tm._build_runtime(task)
    assert before.context_budget == 80000
    assert before.context_budget_source == "file"
    assert (tm.round_settings_for(task.id).context_budget, tm.round_settings_for(task.id).context_budget_source) == (80000, "file")

    tm.save_runtime_settings(
        context_token_budget_override=90000, override_provided=True
    )
    # The running round keeps its frozen value until the next _build_runtime.
    assert before.context_budget == 80000
    assert (tm.round_settings_for(task.id).context_budget, tm.round_settings_for(task.id).context_budget_source) == (80000, "file")

    after = tm._build_runtime(task)
    assert after.context_budget == 90000
    assert after.context_budget_source == "file"
    assert (tm.round_settings_for(task.id).context_budget, tm.round_settings_for(task.id).context_budget_source) == (90000, "file")


def test_compress_strategy_freezes_at_round_start(tmp_path):
    """#394: a mid-round strategy save affects only the next round."""
    settings = make_settings(tmp_path)
    tm = make_manager(settings)
    task = _task(settings)

    tm.save_runtime_settings(
        context_compress_strategy="truncate", strategy_provided=True
    )
    before = tm._build_runtime(task)
    assert before.context_compress_strategy == "truncate"
    assert tm.round_settings_for(task.id).context_compress_strategy == "truncate"

    tm.save_runtime_settings(
        context_compress_strategy="summarize", strategy_provided=True
    )
    # The running round keeps its frozen strategy until the next build.
    assert before.context_compress_strategy == "truncate"
    assert tm.round_settings_for(task.id).context_compress_strategy == "truncate"

    after = tm._build_runtime(task)
    assert after.context_compress_strategy == "summarize"
    assert tm.round_settings_for(task.id).context_compress_strategy == "summarize"


def test_compress_strategy_next_round_changes_the_compression_path(tmp_path):
    """#394: the frozen runtime strategy is what compress_messages receives."""
    settings = make_settings(
        tmp_path,
        context_token_budget=100,
        context_keep_recent=2,
    )
    tm = make_manager(settings)
    task = _task(settings)

    tm.save_runtime_settings(
        context_compress_strategy="truncate", strategy_provided=True
    )
    old_runtime = tm._build_runtime(task)
    tm.save_runtime_settings(
        context_compress_strategy="summarize", strategy_provided=True
    )
    next_runtime = tm._build_runtime(task)

    def state_with_history() -> AgentState:
        state = initial_agent_state(task_id=task.id, user_input="x")
        state["messages"] = [
            {
                "role": "user" if i % 2 == 0 else "assistant",
                "content": "y" * 200,
            }
            for i in range(20)
        ]
        return state

    old_runtime._build_messages(state_with_history(), "SYS")
    next_runtime._build_messages(state_with_history(), "SYS")

    strategies = [
        event["data"]["strategy"]
        for event in tm.event_bus.replay(task.id)
        if event["type"] == "context_compressed"
    ]
    assert strategies == ["truncate", "summarize"]


def test_build_runtime_reads_default_and_env_context_budget(tmp_path):
    default_settings = make_settings(tmp_path / "default")
    default_tm = make_manager(default_settings)
    default_runtime = default_tm._build_runtime(_task(default_settings))
    assert default_runtime.context_budget == 32000
    assert default_runtime.context_budget_source == "default"

    env_settings = make_settings(tmp_path / "env", context_token_budget=64000)
    env_tm = make_manager(env_settings)
    env_runtime = env_tm._build_runtime(_task(env_settings))
    assert env_runtime.context_budget == 64000
    assert env_runtime.context_budget_source == "env"


def test_model_window_drives_the_effective_budget(tmp_path):
    """362c-AC4 store side: a 200k entry yields 160000/model, never 32000."""
    settings = make_settings(tmp_path)
    tm = make_manager(settings)
    tm.models.update_model("default", "default", context_window=200000)

    snapshot = tm.runtime_settings.snapshot()
    assert snapshot.context_token_budget == 160000
    assert snapshot.context_token_budget_override is None
    assert snapshot.context_token_budget_source == "model"
    assert snapshot.context_window == 200000

    runtime = tm._build_runtime(_task(settings))
    assert runtime.context_budget == 160000
    assert runtime.context_budget_source == "model"
    assert runtime.context_window == 200000


def test_env_still_wins_over_the_model_window(tmp_path):
    """362c-AC2 end-to-end: an explicit Settings value beats auto derivation."""
    settings = make_settings(tmp_path, context_token_budget=80000)
    tm = make_manager(settings)
    tm.models.update_model("default", "default", context_window=200000)

    snapshot = tm.runtime_settings.snapshot()
    assert snapshot.context_token_budget == 80000
    assert snapshot.context_token_budget_source == "env"
    assert snapshot.context_token_budget_override is None
    assert snapshot.context_window == 200000


def test_model_window_freezes_at_round_start_and_next_round_recomputes(tmp_path):
    """362c-AC5: a mid-round window change never mutates the built runtime."""
    settings = make_settings(tmp_path)
    tm = make_manager(settings)
    tm.models.update_model("default", "default", context_window=200000)
    task = _task(settings)

    before = tm._build_runtime(task)
    assert (before.context_budget, before.context_budget_source) == (160000, "model")
    assert (tm.round_settings_for(task.id).context_budget, tm.round_settings_for(task.id).context_budget_source) == (160000, "model")

    tm.models.update_model("default", "default", context_window=100000)
    assert before.context_budget == 160000
    assert before.context_budget_source == "model"
    assert (tm.round_settings_for(task.id).context_budget, tm.round_settings_for(task.id).context_budget_source) == (160000, "model")

    after = tm._build_runtime(task)
    assert (after.context_budget, after.context_budget_source) == (80000, "model")


def test_high_file_override_is_not_clamped(tmp_path):
    """362c-AC8 store side: the explicit value wins, source stays file."""
    settings = make_settings(tmp_path)
    tm = make_manager(settings)
    tm.models.update_model("default", "default", context_window=200000)

    saved = tm.save_runtime_settings(
        context_token_budget_override=500000, override_provided=True
    )
    assert saved.context_token_budget == 500000
    assert saved.context_token_budget_source == "file"
    assert saved.context_window == 200000


def test_subagent_inherits_the_parent_round_context_budget(tmp_path, monkeypatch):
    """362b-AC9: the child sees the parent round's frozen budget, not live."""
    settings = make_settings(tmp_path, context_token_budget=64000)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    settings.artifacts_path.mkdir(parents=True, exist_ok=True)
    parent = _task(settings)
    assert tm.persistence.save_task(parent)

    tm.save_runtime_settings(
        context_token_budget_override=80000, override_provided=True
    )
    tm._build_runtime(parent)
    tm.save_runtime_settings(
        context_token_budget_override=1000, override_provided=True
    )

    captured: dict = {}
    import backend.core.agent.nodes as nodes_module

    real_runtime = nodes_module.AgentRuntime

    class RecordingRuntime(real_runtime):
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            super().__init__(*args, **kwargs)
            captured["context_compress_strategy"] = (
                self.context_compress_strategy
            )

    monkeypatch.setattr(nodes_module, "AgentRuntime", RecordingRuntime)
    assert tm._subagent is not None
    result = tm._subagent.run_subtask(
        SubTaskSpec(
            subtask_id="parent:sub:budget",
            name="budget",
            instruction="ok",
            parent_task_id=parent.id,
            round_no=1,
        )
    )

    assert result.status == "completed"
    assert captured["context_budget"] == 80000
    assert captured["context_budget_source"] == "file"


def test_subagent_inherits_the_parent_round_compress_strategy(tmp_path, monkeypatch):
    """#394: the child sees the parent round's frozen strategy, not live."""
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    settings.artifacts_path.mkdir(parents=True, exist_ok=True)
    parent = _task(settings)
    assert tm.persistence.save_task(parent)

    tm.save_runtime_settings(
        context_compress_strategy="summarize", strategy_provided=True
    )
    tm._build_runtime(parent)
    tm.save_runtime_settings(
        context_compress_strategy="truncate", strategy_provided=True
    )

    captured: dict = {}
    import backend.core.agent.nodes as nodes_module

    real_runtime = nodes_module.AgentRuntime

    class RecordingRuntime(real_runtime):
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            super().__init__(*args, **kwargs)
            captured["context_compress_strategy"] = (
                self.context_compress_strategy
            )

    monkeypatch.setattr(nodes_module, "AgentRuntime", RecordingRuntime)
    assert tm._subagent is not None
    result = tm._subagent.run_subtask(
        SubTaskSpec(
            subtask_id="parent:sub:strategy",
            name="strategy",
            instruction="ok",
            parent_task_id=parent.id,
            round_no=1,
        )
    )

    assert result.status == "completed"
    assert captured["context_compress_strategy"] == "summarize"


def test_subagent_compression_event_uses_the_parent_round_budget(tmp_path):
    """362b-AC9: the child's event carries the parent round's frozen budget."""
    settings = make_settings(
        tmp_path, context_token_budget=64000, context_keep_recent=2
    )
    tm = make_manager(settings, _LongContentWriteLLM())
    settings.artifacts_path.mkdir(parents=True, exist_ok=True)
    parent = _task(settings)
    assert tm.persistence.save_task(parent)

    tm.save_runtime_settings(
        context_token_budget_override=100, override_provided=True
    )
    parent_runtime = tm._build_runtime(parent)
    assert parent_runtime.context_budget == 100
    # Live setting changes after the parent round was built.
    tm.save_runtime_settings(
        context_token_budget_override=5, override_provided=True
    )

    subtask_id = "parent:sub:event"
    assert tm._subagent is not None
    tm._subagent.run_subtask(
        SubTaskSpec(
            subtask_id=subtask_id,
            name="event",
            instruction="go",
            parent_task_id=parent.id,
            round_no=1,
        )
    )

    events = [
        event
        for event in tm.event_bus.replay(subtask_id)
        if event["type"] == "context_compressed"
    ]
    assert events, "the long child turn must compress against the inherited budget"
    assert events[-1]["data"]["budget"] == 100
    assert events[-1]["data"]["budget_source"] == "file"


def test_subagent_inherits_the_parent_model_budget_and_window(tmp_path):
    """362c-AC5: the child keeps the parent round's model-derived pair."""
    settings = make_settings(
        tmp_path, context_keep_recent=2
    )
    tm = make_manager(settings, _LongContentWriteLLM())
    settings.artifacts_path.mkdir(parents=True, exist_ok=True)
    tm.models.update_model("default", "default", context_window=1000)
    parent = _task(settings)
    assert tm.persistence.save_task(parent)

    parent_runtime = tm._build_runtime(parent)
    assert (parent_runtime.context_budget, parent_runtime.context_budget_source) == (
        800,
        "model",
    )
    assert parent_runtime.context_window == 1000
    # A mid-round model-window edit must not leak into the spawned child.
    tm.models.update_model("default", "default", context_window=100)

    subtask_id = "parent:sub:model-window"
    assert tm._subagent is not None
    tm._subagent.run_subtask(
        SubTaskSpec(
            subtask_id=subtask_id,
            name="model-window",
            instruction="go",
            parent_task_id=parent.id,
            round_no=1,
        )
    )

    events = [
        event
        for event in tm.event_bus.replay(subtask_id)
        if event["type"] == "context_compressed"
    ]
    assert events, "the child must compress against the inherited model budget"
    assert events[-1]["data"]["budget"] == 800
    assert events[-1]["data"]["budget_source"] == "model"
    assert events[-1]["data"]["context_window"] == 1000


def test_context_compressed_event_carries_effective_budget_and_source(tmp_path):
    """362b-AC10: the event uses the same integer/enum as GET."""
    settings = make_settings(
        tmp_path, context_token_budget=64000, context_keep_recent=2
    )
    tm = make_manager(settings)
    settings.artifacts_path.mkdir(parents=True, exist_ok=True)
    task = _task(settings)
    tm.save_runtime_settings(
        context_token_budget_override=100, override_provided=True
    )
    runtime = tm._build_runtime(task)

    state = initial_agent_state(task_id=task.id, user_input="x")
    state["messages"] = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": "y" * 200}
        for i in range(20)
    ]
    runtime._build_messages(state, "SYS")

    events = [
        event
        for event in tm.event_bus.replay(task.id)
        if event["type"] == "context_compressed"
    ]
    assert events, "a long history above the frozen budget must compress"
    assert events[-1]["data"]["budget"] == 100
    assert events[-1]["data"]["budget_source"] == "file"


def test_context_compressed_event_reports_the_model_budget(tmp_path):
    """362c-AC4: a 200k model compresses at 160000/model, never 32000."""
    settings = make_settings(tmp_path, context_keep_recent=2)
    tm = make_manager(settings)
    tm.models.update_model("default", "default", context_window=200000)
    task = _task(settings)
    runtime = tm._build_runtime(task)

    state = initial_agent_state(task_id=task.id, user_input="x")
    state["messages"] = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": "x" * 20000}
        for i in range(40)
    ]
    runtime._build_messages(state, "SYS")

    events = [
        event
        for event in tm.event_bus.replay(task.id)
        if event["type"] == "context_compressed"
    ]
    assert events
    payload = events[-1]["data"]
    assert payload["budget"] == 160000
    assert payload["budget_source"] == "model"
    assert payload["context_window"] == 200000
    assert payload["budget"] != 32000


def test_high_override_event_keeps_the_override_and_window(tmp_path):
    """362c-AC8 event side: no clamp; the source stays file."""
    settings = make_settings(tmp_path, context_keep_recent=2)
    tm = make_manager(settings)
    tm.models.update_model("default", "default", context_window=1000)
    task = _task(settings)
    assert tm.persistence.save_task(task)
    tm.save_runtime_settings(
        context_token_budget_override=5000, override_provided=True
    )
    runtime = tm._build_runtime(task)
    assert (runtime.context_budget, runtime.context_budget_source) == (5000, "file")
    assert runtime.context_window == 1000

    state = initial_agent_state(task_id=task.id, user_input="x")
    state["messages"] = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": "z" * 2000}
        for i in range(20)
    ]
    runtime._build_messages(state, "SYS")

    events = [
        event
        for event in tm.event_bus.replay(task.id)
        if event["type"] == "context_compressed"
    ]
    assert events
    payload = events[-1]["data"]
    assert payload["budget"] == 5000
    assert payload["budget_source"] == "file"
    assert payload["context_window"] == 1000
    assert payload["budget"] > 1000 * 4 // 5


@pytest.mark.parametrize("source", ["file", "env", "model", "default"])
def test_context_compressed_event_uses_every_budget_source(tmp_path, source):
    """362c-AC7: all four enum values are emitted by the new event path."""
    settings = make_settings(tmp_path)
    task_id = f"source-{source}"
    host = make_agent_host(settings)
    runtime = AgentRuntime(
        task_id=task_id,
        task_manager=host,
        llm=SimpleNamespace(model="fake"),
        tools=[],
        tool_schemas=[],
        context_budget=100,
        context_budget_source=source,
        context_window=125 if source == "model" else None,
    )

    state = initial_agent_state(task_id=task_id, user_input="x")
    state["messages"] = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": "y" * 200}
        for i in range(20)
    ]
    runtime._build_messages(state, "SYS")

    events = [
        event
        for event in host.event_bus.replay(task_id)
        if event["type"] == "context_compressed"
    ]
    assert events
    assert events[-1]["data"]["budget_source"] == source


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
    assert response.json()["data"] == {
        "max_steps": 50,
        "source": "env",
        "context_token_budget": 32000,
        "context_token_budget_override": None,
        "context_token_budget_source": "default",
        "context_compress_strategy": "truncate",
        "context_compress_strategy_source": "default",
    }


def test_api_get_derives_from_the_default_model_window(client):
    """362c-AC4 API side: 200k window -> 160000/model, override null."""
    test_client, _settings, tm = client
    tm.models.update_model("default", "default", context_window=200000)

    response = test_client.get("/api/runtime-settings")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["context_token_budget"] == 160000
    assert data["context_token_budget_override"] is None
    assert data["context_token_budget_source"] == "model"
    assert data["context_window"] == 200000
    assert data["context_token_budget"] != 32000


def test_api_high_override_is_not_clamped_but_warns(client):
    """362c-AC8: an override above the safe value stays as-is."""
    test_client, _settings, tm = client
    tm.models.update_model("default", "default", context_window=200000)

    put = test_client.put(
        "/api/runtime-settings", json={"context_token_budget_override": 500000}
    )

    assert put.status_code == 200
    for data in (put.json()["data"], test_client.get("/api/runtime-settings").json()["data"]):
        assert data["context_token_budget"] == 500000
        assert data["context_token_budget_override"] == 500000
        assert data["context_token_budget_source"] == "file"
        assert data["context_window"] == 200000


def test_api_get_reads_v1_without_rewriting_it(tmp_path):
    """362b-AC1: a v1 file loads and keeps its bytes / mtime."""
    settings = make_settings(tmp_path, context_token_budget=64000)
    path = _write(settings, {"schema_version": 1, "max_steps": 7})
    before = path.read_bytes()
    before_mtime = path.stat().st_mtime_ns
    tm = make_manager(settings)
    with TestClient(app, base_url="http://localhost") as test_client:
        test_client.app.state.settings = settings
        test_client.app.state.event_bus = tm.event_bus
        test_client.app.state.persistence = tm.persistence
        test_client.app.state.task_manager = tm

        response = test_client.get("/api/runtime-settings")

    assert response.status_code == 200
    assert response.json()["data"] == {
        "max_steps": 7,
        "source": "file",
        "context_token_budget": 64000,
        "context_token_budget_override": None,
        "context_token_budget_source": "env",
        "context_compress_strategy": "truncate",
        "context_compress_strategy_source": "default",
    }
    assert path.read_bytes() == before
    assert path.stat().st_mtime_ns == before_mtime


def test_api_put_persists_and_get_returns_file_source(client):
    test_client, settings, _tm = client

    response = test_client.put("/api/runtime-settings", json={"max_steps": 23})

    assert response.status_code == 200
    assert response.json()["data"] == {
        "max_steps": 23,
        "source": "file",
        "context_token_budget": 32000,
        "context_token_budget_override": None,
        "context_token_budget_source": "default",
        "context_compress_strategy": "truncate",
        "context_compress_strategy_source": "file",
    }
    assert json.loads(_path(settings).read_text(encoding="utf-8"))["max_steps"] == 23
    assert test_client.get("/api/runtime-settings").json()["data"] == {
        "max_steps": 23,
        "source": "file",
        "context_token_budget": 32000,
        "context_token_budget_override": None,
        "context_token_budget_source": "default",
        "context_compress_strategy": "truncate",
        "context_compress_strategy_source": "file",
    }


def test_api_put_only_max_steps_keeps_env_budget_source(tmp_path):
    """362b-AC4 through the API: omit override, do not materialise env."""
    settings = make_settings(tmp_path, max_steps=50, context_token_budget=64000)
    tm = make_manager(settings)
    with TestClient(app, base_url="http://localhost") as test_client:
        test_client.app.state.settings = settings
        test_client.app.state.event_bus = tm.event_bus
        test_client.app.state.persistence = tm.persistence
        test_client.app.state.task_manager = tm

        response = test_client.put("/api/runtime-settings", json={"max_steps": 23})

    assert response.status_code == 200
    assert response.json()["data"]["context_token_budget"] == 64000
    assert response.json()["data"]["context_token_budget_override"] is None
    assert response.json()["data"]["context_token_budget_source"] == "env"
    payload = json.loads(_path(settings).read_text(encoding="utf-8"))
    assert "context_token_budget_override" in payload
    assert payload["context_token_budget_override"] is None


def test_api_put_override_and_clear_roundtrip(client):
    """362b-AC3/AC5: override saves, partial max_steps preserves it, null clears."""
    test_client, _settings, _tm = client

    first = test_client.put(
        "/api/runtime-settings", json={"context_token_budget_override": 80000}
    )
    assert first.status_code == 200
    assert first.json()["data"]["context_token_budget"] == 80000
    assert first.json()["data"]["context_token_budget_override"] == 80000
    assert first.json()["data"]["context_token_budget_source"] == "file"

    second = test_client.put("/api/runtime-settings", json={"max_steps": 23})
    assert second.status_code == 200
    assert second.json()["data"]["max_steps"] == 23
    assert second.json()["data"]["context_token_budget_override"] == 80000
    assert second.json()["data"]["context_token_budget_source"] == "file"

    cleared = test_client.put(
        "/api/runtime-settings", json={"context_token_budget_override": None}
    )
    assert cleared.status_code == 200
    assert cleared.json()["data"]["context_token_budget_override"] is None
    assert cleared.json()["data"]["context_token_budget"] == 32000
    assert cleared.json()["data"]["context_token_budget_source"] == "default"


def test_api_put_strategy_persists_and_invalid_is_readable_422(client):
    """#394: strategy GET/PUT shape, persistence, and readable 422 errors."""
    test_client, settings, _tm = client

    saved = test_client.put(
        "/api/runtime-settings",
        json={"context_compress_strategy": "summarize"},
    )
    assert saved.status_code == 200
    data = saved.json()["data"]
    assert data["context_compress_strategy"] == "summarize"
    assert data["context_compress_strategy_source"] == "file"
    payload = json.loads(_path(settings).read_text(encoding="utf-8"))
    assert payload["schema_version"] == 3
    assert payload["context_compress_strategy"] == "summarize"
    before = _path(settings).read_bytes()

    for body in (
        {"context_compress_strategy": "bogus"},
        {"context_compress_strategy": None},
        {"context_compress_strategy": 1},
    ):
        response = test_client.put("/api/runtime-settings", json=body)
        assert response.status_code == 422, response.text
        if body["context_compress_strategy"] == "bogus":
            assert "truncate 或 summarize" in response.text
    assert _path(settings).read_bytes() == before

    current = test_client.get("/api/runtime-settings").json()["data"]
    assert current["context_compress_strategy"] == "summarize"
    assert current["context_compress_strategy_source"] == "file"


def test_api_rejects_zero_without_touching_the_file(client):
    test_client, settings, _tm = client
    old = _write(settings, {"schema_version": 1, "max_steps": 2})
    before = old.read_bytes()

    response = test_client.put("/api/runtime-settings", json={"max_steps": 0})

    assert response.status_code == 422
    assert old.read_bytes() == before


@pytest.mark.parametrize(
    "body,status",
    [
        ({}, 422),
        ({"max_steps": None}, 422),
        ({"max_steps": 0}, 422),
        ({"context_token_budget_override": 0}, 400),
        ({"context_token_budget_override": "80000"}, 422),
        ({"context_token_budget_override": True}, 422),
        ({"max_steps": "abc"}, 422),
        ({"context_compress_strategy": "bogus"}, 422),
        ({"context_compress_strategy": None}, 422),
        ({"context_compress_strategy": 1}, 422),
    ],
)
def test_api_put_error_matrix(client, body, status):
    """362b-AC8 / §5.2.1: schema errors 422, store validation 400."""
    test_client, settings, _tm = client
    old = _write(settings, {"schema_version": 1, "max_steps": 2})
    before = old.read_bytes()

    response = test_client.put("/api/runtime-settings", json=body)

    assert response.status_code == status, response.text
    assert old.read_bytes() == before


def test_api_override_zero_400_is_distinct_from_max_steps_zero_422(client):
    test_client, _settings, _tm = client

    assert test_client.put(
        "/api/runtime-settings", json={"max_steps": 0}
    ).status_code == 422
    assert test_client.put(
        "/api/runtime-settings", json={"context_token_budget_override": 0}
    ).status_code == 400


def test_api_write_failure_is_500_and_keeps_the_old_file(client, monkeypatch):
    test_client, settings, _tm = client
    old = _write(settings, {"schema_version": 1, "max_steps": 2})
    before = old.read_bytes()

    def boom(*_args, **_kwargs):
        raise PermissionError("held")

    monkeypatch.setattr("backend.services.runtime_settings.os.replace", boom)

    response = test_client.put("/api/runtime-settings", json={"max_steps": 3})

    assert response.status_code == 500
    assert "旧文件未被修改" in response.json()["detail"]
    assert old.read_bytes() == before
