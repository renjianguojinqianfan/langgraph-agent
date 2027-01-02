"""#243 P2-2 A2 (D-34): /api/providers, model catalog, discovery, task switch."""

from __future__ import annotations

import time

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.core.llm.anthropic_native import AnthropicClient
from backend.core.llm.client import LLMResponse, MockLLMClient
from backend.main import app
from backend.services import model_store as model_store_module
from backend.services.model_store import (
    DISCOVER_MAX_BYTES,
    DISCOVER_TIMEOUT_SEC,
    PROTOCOL_ANTHROPIC,
    ModelStore,
    Provider,
    ProviderDiscoveryError,
    discover_draft_models,
    discover_provider_models,
)
from backend.tests.conftest import make_manager, make_settings

SENTINEL = "provider-api-key-sentinel-do-not-leak"
_TEST_ENV_NAME = "QIANFAN_TEST_PROVIDER_KEY"


def _client(tmp_path):
    settings = make_settings(tmp_path)
    tm = make_manager(settings, MockLLMClient(final_answer="ok"))
    client = TestClient(app, base_url="http://localhost")
    client.__enter__()
    client.app.state.task_manager = tm
    return client, tm


def _create_provider(client, provider_id="bailian", **overrides):
    body = {
        "id": provider_id,
        "name": "Bailian",
        "protocol": "openai-compatible",
        "base_url": "https://dashscope.test/v1",
        "api_key_env": _TEST_ENV_NAME,
    }
    body.update(overrides)
    response = client.post("/api/providers", json=body)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _wait_parked(tm, task_id, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = tm.get_task(task_id)
        if task is not None and task.status.value in ("INTERRUPTED", "FAILED"):
            return task
        time.sleep(0.02)
    raise AssertionError("task never parked")


# ── provider CRUD ──
def test_provider_crud_round_trip_never_echoes_the_key(tmp_path, monkeypatch):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        created = _create_provider(client, key=SENTINEL)
        assert created["id"] == "bailian"
        assert created["protocol"] == "openai-compatible"
        assert created["base_url"] == "https://dashscope.test/v1"
        assert created["key_set"] is True
        assert created["key_source"] == "pasted"
        assert "key" not in created
        assert SENTINEL not in str(created)

        listing = client.get("/api/providers")
        assert listing.status_code == 200
        assert SENTINEL not in listing.text
        data = listing.json()["data"]
        assert data["default"] == "default"
        assert {provider["id"] for provider in data["providers"]} == {"default", "bailian"}

        updated = client.put(
            "/api/providers/bailian",
            json={"name": "Renamed", "base_url": "https://dashscope.test/v2"},
        )
        assert updated.status_code == 200
        assert updated.json()["data"]["name"] == "Renamed"
        assert updated.json()["data"]["base_url"] == "https://dashscope.test/v2"
        assert updated.json()["data"]["id"] == "bailian"
        assert updated.json()["data"]["key_set"] is True
        assert SENTINEL not in updated.text

        # D-34: the provider id is immutable; an id in the body is ignored.
        renamed = client.put("/api/providers/bailian", json={"id": "other", "name": "Still"})
        assert renamed.status_code == 200
        assert renamed.json()["data"]["id"] == "bailian"

        cleared = client.put("/api/providers/bailian", json={"key": ""})
        assert cleared.status_code == 200
        assert cleared.json()["data"]["key_set"] is False
        assert cleared.json()["data"]["key_source"] == "none"

        assert client.delete("/api/providers/bailian").status_code == 200
        assert client.put("/api/providers/bailian", json={"name": "x"}).status_code == 404
        assert client.delete("/api/providers/bailian").status_code == 404
    finally:
        client.__exit__(None, None, None)


def test_provider_validation_errors_map_to_400(tmp_path):
    client, tm = _client(tmp_path)
    try:
        bad_bodies = [
            {"id": "Bad_ID", "base_url": "https://example.test/v1"},
            {"id": "ok-id", "base_url": "ftp://example.test/v1"},
            {"id": "ok-id", "base_url": "https://example.test/v1", "protocol": "grpc"},
            {"id": "ok-id", "base_url": "https://example.test/v1", "api_key_env": "not a name"},
        ]
        for body in bad_bodies:
            response = client.post("/api/providers", json=body)
            assert response.status_code == 400, (body, response.text)

        _create_provider(client)
        duplicate = client.post(
            "/api/providers",
            json={"id": "bailian", "base_url": "https://other.test/v1"},
        )
        assert duplicate.status_code == 400
        assert "already exists" in duplicate.json()["detail"]

        # PR B contract change: both supported protocols are now writable
        # (the A2 assertion here was "anthropic create/edit -> 400").
        anthropic = client.post(
            "/api/providers",
            json={
                "id": "claude",
                "base_url": "https://api.anthropic.test/v1",
                "protocol": PROTOCOL_ANTHROPIC,
            },
        )
        assert anthropic.status_code == 200
        assert anthropic.json()["data"]["protocol"] == PROTOCOL_ANTHROPIC
        switched = client.put(
            "/api/providers/bailian", json={"protocol": PROTOCOL_ANTHROPIC}
        )
        assert switched.status_code == 200
        assert switched.json()["data"]["protocol"] == PROTOCOL_ANTHROPIC
    finally:
        client.__exit__(None, None, None)


# ── model catalog ──
def test_provider_catalog_crud_and_default_handling(tmp_path):
    client, tm = _client(tmp_path)
    try:
        _create_provider(client)
        first = client.post(
            "/api/providers/bailian/models", json={"model": "qwen-max", "name": "Qwen Max"}
        )
        assert first.status_code == 200
        entry = first.json()["data"]
        assert entry["provider_id"] == "bailian"
        assert entry["model"] == "qwen-max"
        assert entry["name"] == "Qwen Max"
        assert entry["source"] == "manual"
        assert entry["id"]

        listing = client.get("/api/providers/bailian/models")
        assert listing.status_code == 200
        assert [m["id"] for m in listing.json()["data"]["models"]] == [entry["id"]]
        assert listing.json()["data"]["default"] == "default"

        duplicate = client.post("/api/providers/bailian/models", json={"model": "qwen-max"})
        assert duplicate.status_code == 400
        assert client.get("/api/providers/nope/models").status_code == 404
        assert client.post("/api/providers/nope/models", json={"model": "m"}).status_code == 404

        second = client.post("/api/providers/bailian/models", json={"model": "qwen-plus"})
        second_id = second.json()["data"]["id"]
        assert client.post(f"/api/models/{second_id}/default").status_code == 200
        assert client.get("/api/providers/bailian/models").json()["data"]["default"] == second_id

        # Deleting the default entry moves the default back to a live entry.
        assert client.delete(f"/api/providers/bailian/models/{second_id}").status_code == 200
        catalog = client.get("/api/providers/bailian/models").json()["data"]
        assert catalog["default"] == "default"
        assert tm.models.get_model(catalog["default"]) is not None
        assert client.delete("/api/providers/bailian/models/nope").status_code == 404

        # Deleting the provider removes its catalog entries too.
        assert client.delete("/api/providers/bailian").status_code == 200
        assert client.get("/api/providers/bailian/models").status_code == 404
        # The flat legacy read face is gone (ADR 0013 decision 1).
        assert client.get("/api/models").status_code == 404
    finally:
        client.__exit__(None, None, None)


def test_last_model_and_last_provider_are_protected(tmp_path):
    client, tm = _client(tmp_path)
    try:
        assert (
            client.delete("/api/providers/default/models/default").status_code == 409
        )
        assert client.delete("/api/providers/default").status_code == 409
    finally:
        client.__exit__(None, None, None)


# ── task model switching (both payload shapes) ──
def test_task_model_switch_accepts_entry_id_and_provider_pair(tmp_path):
    client, tm = _client(tmp_path)
    try:
        _create_provider(client)
        entry = client.post(
            "/api/providers/bailian/models", json={"model": "qwen-max"}
        ).json()["data"]
        task_id = client.post("/api/tasks", json={"input": "hi"}).json()["data"]["task_id"]
        _wait_parked(tm, task_id)

        switched = client.put(f"/api/tasks/{task_id}/model", json={"model": entry["id"]})
        assert switched.status_code == 200
        payload = switched.json()["data"]
        assert payload["model"] == entry["id"]
        assert payload["task"]["model"] == entry["id"]

        raw = client.put(
            f"/api/tasks/{task_id}/model",
            json={"provider": "bailian", "model": "qwen-raw"},
        )
        assert raw.status_code == 200
        raw_payload = raw.json()["data"]
        assert raw_payload["task"]["model"] == raw_payload["model"]
        catalog = client.get("/api/providers/bailian/models").json()["data"]["models"]
        created = next(m for m in catalog if m["id"] == raw_payload["model"])
        assert created == {
            "id": raw_payload["model"],
            "provider_id": "bailian",
            "model": "qwen-raw",
            "name": "qwen-raw",
            "source": "manual",
            # D-36: absent sampling overrides are stored explicitly as None.
            "temperature": None,
            "max_tokens": None,
            "thinking": None,
            "reasoning_effort": None,
            # 362a: new optional field, absent = unknown.
            "context_window": None,
        }

        # The same pair reuses one entry instead of growing the catalog.
        again = client.put(
            f"/api/tasks/{task_id}/model",
            json={"provider": "bailian", "model": "qwen-raw"},
        )
        assert again.json()["data"]["model"] == raw_payload["model"]
        assert len(client.get("/api/providers/bailian/models").json()["data"]["models"]) == 2

        assert client.put(f"/api/tasks/{task_id}/model", json={"model": "nope"}).status_code == 409
        assert (
            client.put(
                f"/api/tasks/{task_id}/model", json={"provider": "nope", "model": "m"}
            ).status_code
            == 404
        )
        assert (
            client.put(
                f"/api/tasks/{task_id}/model", json={"provider": "bailian"}
            ).status_code
            == 422
        )
    finally:
        client.__exit__(None, None, None)


def test_anthropic_model_builds_the_adapter_and_fails_readably_without_a_key(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    settings = make_settings(tmp_path, use_mock_llm=False)
    tm = make_manager(settings, None)
    tm.models.add_provider(
        id="claude",
        name="Claude",
        protocol=PROTOCOL_ANTHROPIC,
        base_url="https://api.anthropic.test/v1",
        api_key_env=_TEST_ENV_NAME,
    )
    entry = tm.models.add_model("claude", model="claude-3")
    task_id = tm.create_task("m", "hi", model=entry.id)

    # PR B contract change: this used to fail with "protocol not supported".
    # Now the real adapter is built and a missing key is the readable failure.
    with pytest.raises(ValueError, match="no API key"):
        tm.llm_for_task_id(task_id)

    tm.models.set_provider_key("claude", "sk-test")
    client = tm.llm_for_task_id(task_id)
    assert isinstance(client, AnthropicClient)
    assert client.model == "claude-3"

    # thinking / reasoning_effort are refused at the write face for an
    # anthropic card (MEDIUM-2a): writable-but-never-runnable is worse than a
    # readable 400. The adapter's constructor keeps the same guard as defense
    # in depth.
    with pytest.raises(ValueError, match="thinking"):
        tm.update_model_entry("claude", entry.id, thinking=True)
    with pytest.raises(ValueError, match="reasoning_effort"):
        tm.update_model_entry("claude", entry.id, reasoning_effort="high")


# ── discovery ──
def test_discover_previews_without_persisting_or_echoing_the_key(tmp_path, monkeypatch):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        _create_provider(client, key=SENTINEL)
        client.post("/api/providers/bailian/models", json={"model": "qwen-max"})
        calls = []

        def fake_discover(provider, key, *, transport=None):
            calls.append((provider.id, key))
            return [
                {"model": "qwen-max", "name": "Qwen Max"},
                {"model": "qwen-plus", "name": "Qwen Plus"},
            ]

        monkeypatch.setattr(model_store_module, "discover_provider_models", fake_discover)
        response = client.post("/api/providers/bailian/models/discover")
        assert response.status_code == 200
        assert SENTINEL not in response.text
        assert response.json()["data"]["models"] == [
            {"model": "qwen-max", "name": "Qwen Max", "added": True},
            {"model": "qwen-plus", "name": "Qwen Plus", "added": False},
        ]
        assert calls == [("bailian", SENTINEL)]
        # Preview only: nothing was added to the catalog.
        catalog = client.get("/api/providers/bailian/models").json()["data"]["models"]
        assert [m["model"] for m in catalog] == ["qwen-max"]
        assert client.post("/api/providers/nope/models/discover").status_code == 404
    finally:
        client.__exit__(None, None, None)


def test_discover_anthropic_and_upstream_errors_are_readable(tmp_path, monkeypatch):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        # The HTTP write face refuses anthropic (A2); a stored card can still
        # exist (hand-edited file / future channel), and discovery must refuse
        # it readably before any request goes out.
        tm.models.add_provider(
            id="claude",
            name="Claude",
            protocol=PROTOCOL_ANTHROPIC,
            base_url="https://api.anthropic.test/v1",
            api_key_env=_TEST_ENV_NAME,
            key=SENTINEL,
        )
        refused = client.post("/api/providers/claude/models/discover")
        assert refused.status_code == 400
        assert "协议暂不支持发现" in refused.json()["detail"]
        assert SENTINEL not in refused.text

        def leaky_discover(provider, key, *, transport=None):
            raise ProviderDiscoveryError(f"upstream rejected {SENTINEL}")

        monkeypatch.setattr(model_store_module, "discover_provider_models", leaky_discover)
        leaked = client.post("/api/providers/claude/models/discover")
        assert leaked.status_code == 400
        assert SENTINEL not in leaked.text
        assert "[redacted]" in leaked.json()["detail"]
    finally:
        client.__exit__(None, None, None)


# ── #352: atomic provider + model catalog creation ──
def test_provider_create_with_models_creates_the_whole_catalog_atomically(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        response = client.post(
            "/api/providers",
            json={
                "id": "bailian",
                "name": "Bailian",
                "protocol": "openai-compatible",
                "base_url": "https://dashscope.test/v1",
                "api_key_env": _TEST_ENV_NAME,
                "key": SENTINEL,
                "models": [
                    {"model": "qwen-max", "name": "Qwen Max"},
                    {"model": "qwen-plus"},
                ],
            },
        )
        assert response.status_code == 200, response.text
        created = response.json()["data"]
        assert created["id"] == "bailian"
        assert created["key_set"] is True
        assert SENTINEL not in response.text

        catalog = client.get("/api/providers/bailian/models").json()["data"]["models"]
        assert [(m["model"], m["name"], m["source"]) for m in catalog] == [
            ("qwen-max", "Qwen Max", "manual"),
            ("qwen-plus", "qwen-plus", "manual"),
        ]
        assert all(m["provider_id"] == "bailian" for m in catalog)
        assert all(m["temperature"] is None for m in catalog)

        # The store kept the existing v2 schema and reloads the catalog.
        raw = tm.models.data_file.read_text(encoding="utf-8")
        assert '"schema_version": 2' in raw
        reloaded = ModelStore(tm.settings, home_dir=tm.settings.data_path / "home")
        assert [m["model"] for m in reloaded.list_models("bailian")] == [
            "qwen-max",
            "qwen-plus",
        ]
    finally:
        client.__exit__(None, None, None)


def test_provider_create_rolls_back_on_a_duplicate_second_entry(tmp_path, monkeypatch):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        before = client.get("/api/providers").json()["data"]
        response = client.post(
            "/api/providers",
            json={
                "id": "bailian",
                "base_url": "https://dashscope.test/v1",
                "api_key_env": _TEST_ENV_NAME,
                "key": SENTINEL,
                "models": [{"model": "m1"}, {"model": "m1"}],
            },
        )
        assert response.status_code == 400, response.text
        assert "already exists" in response.json()["detail"]
        assert SENTINEL not in response.text

        # Neither half of the transaction survived, including the credential.
        assert client.get("/api/providers").json()["data"] == before
        assert "bailian" not in tm.models.data_file.read_text(encoding="utf-8")
        assert not tm.models.credentials_file.exists()

        # The same id is still free to be created correctly afterwards.
        created = _create_provider(
            client, models=[{"model": "m1"}, {"model": "m2"}]
        )
        assert created["id"] == "bailian"
        catalog = client.get("/api/providers/bailian/models").json()["data"]["models"]
        assert [m["model"] for m in catalog] == ["m1", "m2"]
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize(
    "bad_models",
    [
        [{"model": "m1"}, {"model": "   "}],
        [{"model": "m1"}, {"model": "m2", "temperature": 3.0}],
    ],
)
def test_provider_create_rolls_back_on_any_bad_entry(
    tmp_path, monkeypatch, bad_models
):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        response = client.post(
            "/api/providers",
            json={
                "id": "bailian",
                "base_url": "https://dashscope.test/v1",
                "api_key_env": _TEST_ENV_NAME,
                "key": SENTINEL,
                "models": bad_models,
            },
        )
        assert response.status_code == 400, response.text
        assert SENTINEL not in response.text
        ids = {p["id"] for p in client.get("/api/providers").json()["data"]["providers"]}
        assert "bailian" not in ids
        assert "bailian" not in tm.models.data_file.read_text(encoding="utf-8")
        assert not tm.models.credentials_file.exists()
    finally:
        client.__exit__(None, None, None)


def test_provider_create_with_models_rolls_back_when_the_key_write_fails(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        original_open = model_store_module.os.open

        def deny(*args, **kwargs):
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(model_store_module.os, "open", deny)
        refused = client.post(
            "/api/providers",
            json={
                "id": "bailian",
                "base_url": "https://dashscope.test/v1",
                "api_key_env": _TEST_ENV_NAME,
                "key": SENTINEL,
                "models": [{"model": "m1"}, {"model": "m2"}],
            },
        )
        assert refused.status_code == 409, refused.text
        assert SENTINEL not in refused.text
        assert (
            client.get("/api/providers/bailian/models").status_code == 404
        )

        monkeypatch.setattr(model_store_module.os, "open", original_open)
        created = _create_provider(client, models=[{"model": "m1"}])
        assert created["id"] == "bailian"
        catalog = client.get("/api/providers/bailian/models").json()["data"]["models"]
        assert [m["model"] for m in catalog] == ["m1"]
    finally:
        client.__exit__(None, None, None)


def test_provider_create_without_models_keeps_the_existing_behavior(tmp_path):
    client, tm = _client(tmp_path)
    try:
        created = _create_provider(client)
        assert created["id"] == "bailian"
        assert client.get("/api/providers/bailian/models").json()["data"]["models"] == []
        assert client.post(
            "/api/providers",
            json={"id": "other", "base_url": "https://other.test/v1", "models": []},
        ).status_code == 200
        assert client.get("/api/providers/other/models").json()["data"]["models"] == []
    finally:
        client.__exit__(None, None, None)


# ── #352: draft discovery (no provider saved) ──
_DRAFT_ENV_NAME = "QIANFAN_TEST_DRAFT_KEY"
_DRAFT_FORM_KEY = "draft-form-key-sentinel-do-not-leak"
_DRAFT_ENV_KEY = "draft-env-key-sentinel-do-not-leak"


def _draft_body(**overrides):
    body = {
        "protocol": "openai-compatible",
        "base_url": "https://draft.test/v1",
        "api_key_env": _DRAFT_ENV_NAME,
    }
    body.update(overrides)
    return body


def test_draft_discovery_returns_candidates_without_persisting_or_echoing_the_key(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(_DRAFT_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        calls = []

        def fake_discover(provider, key, *, transport=None):
            calls.append((provider.protocol, provider.base_url, key))
            return [
                {"model": "qwen-max", "name": "Qwen Max"},
                {"model": "qwen-plus", "name": "Qwen Plus"},
            ]

        monkeypatch.setattr(model_store_module, "discover_provider_models", fake_discover)
        before_providers = client.get("/api/providers").json()["data"]
        before_models_file = tm.models.data_file.read_text(encoding="utf-8")

        response = client.post(
            "/api/providers/discover", json=_draft_body(key=_DRAFT_FORM_KEY)
        )

        assert response.status_code == 200, response.text
        assert response.json()["data"] == {
            "models": [
                {"model": "qwen-max", "name": "Qwen Max"},
                {"model": "qwen-plus", "name": "Qwen Plus"},
            ]
        }
        assert calls == [
            ("openai-compatible", "https://draft.test/v1", _DRAFT_FORM_KEY)
        ]
        assert _DRAFT_FORM_KEY not in response.text
        # Read-only: no provider, catalog entry or credential was written.
        assert client.get("/api/providers").json()["data"] == before_providers
        assert tm.models.data_file.read_text(encoding="utf-8") == before_models_file
        assert not tm.models.credentials_file.exists()
    finally:
        client.__exit__(None, None, None)


def test_draft_discovery_form_key_wins_over_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(_DRAFT_ENV_NAME, _DRAFT_ENV_KEY)
    client, tm = _client(tmp_path)
    try:
        seen = []

        def fake_discover(provider, key, *, transport=None):
            seen.append(key)
            return []

        monkeypatch.setattr(model_store_module, "discover_provider_models", fake_discover)
        response = client.post(
            "/api/providers/discover", json=_draft_body(key=f"  {_DRAFT_FORM_KEY}  ")
        )
        assert response.status_code == 200, response.text
        assert seen == [_DRAFT_FORM_KEY]
        assert _DRAFT_FORM_KEY not in response.text
        assert _DRAFT_ENV_KEY not in response.text
    finally:
        client.__exit__(None, None, None)


def test_draft_discovery_falls_back_to_the_environment_then_no_key(
    tmp_path, monkeypatch
):
    client, tm = _client(tmp_path)
    try:
        seen = []

        def fake_discover(provider, key, *, transport=None):
            seen.append(key)
            return []

        monkeypatch.setattr(model_store_module, "discover_provider_models", fake_discover)

        monkeypatch.setenv(_DRAFT_ENV_NAME, _DRAFT_ENV_KEY)
        from_env = client.post("/api/providers/discover", json=_draft_body(key="   "))
        assert from_env.status_code == 200, from_env.text
        assert seen[-1] == _DRAFT_ENV_KEY
        assert _DRAFT_ENV_KEY not in from_env.text

        monkeypatch.delenv(_DRAFT_ENV_NAME, raising=False)
        without_key = client.post("/api/providers/discover", json=_draft_body())
        assert without_key.status_code == 200, without_key.text
        assert seen[-1] == ""
    finally:
        client.__exit__(None, None, None)


def test_draft_discovery_refuses_anthropic_before_any_request(tmp_path, monkeypatch):
    client, tm = _client(tmp_path)
    try:
        called = []

        def must_not_probe(provider, key, *, transport=None):
            called.append(provider)
            raise AssertionError("no request expected")

        monkeypatch.setattr(model_store_module, "discover_provider_models", must_not_probe)
        response = client.post(
            "/api/providers/discover",
            json=_draft_body(protocol=PROTOCOL_ANTHROPIC, key=_DRAFT_FORM_KEY),
        )
        assert response.status_code == 400, response.text
        assert "协议暂不支持发现" in response.json()["detail"]
        assert "请手动添加模型" in response.json()["detail"]
        assert _DRAFT_FORM_KEY not in response.text
        assert called == []
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize(
    "overrides",
    [
        {"base_url": ""},
        {"base_url": "ftp://draft.test/v1"},
        {"api_key_env": "not a name"},
        {"protocol": "grpc"},
    ],
)
def test_draft_discovery_validates_before_any_request(
    tmp_path, monkeypatch, overrides
):
    client, tm = _client(tmp_path)
    try:
        called = []

        def must_not_probe(provider, key, *, transport=None):
            called.append(provider)
            return []

        monkeypatch.setattr(model_store_module, "discover_provider_models", must_not_probe)
        response = client.post(
            "/api/providers/discover", json=_draft_body(**overrides)
        )
        assert response.status_code == 400, (overrides, response.text)
        assert called == []
    finally:
        client.__exit__(None, None, None)


def test_draft_discovery_failure_is_readable_redacted_and_not_persisted(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(_DRAFT_ENV_NAME, _DRAFT_ENV_KEY)
    client, tm = _client(tmp_path)
    try:
        before_providers = client.get("/api/providers").json()["data"]
        before_models_file = tm.models.data_file.read_text(encoding="utf-8")

        def leaky_discover(provider, key, *, transport=None):
            raise ProviderDiscoveryError(
                f"upstream rejected {_DRAFT_FORM_KEY} and {_DRAFT_ENV_KEY}"
            )

        monkeypatch.setattr(model_store_module, "discover_provider_models", leaky_discover)
        response = client.post(
            "/api/providers/discover", json=_draft_body(key=_DRAFT_FORM_KEY)
        )
        assert response.status_code == 400, response.text
        assert _DRAFT_FORM_KEY not in response.text
        assert _DRAFT_ENV_KEY not in response.text
        assert "[redacted]" in response.json()["detail"]
        assert client.get("/api/providers").json()["data"] == before_providers
        assert tm.models.data_file.read_text(encoding="utf-8") == before_models_file
        assert not tm.models.credentials_file.exists()
    finally:
        client.__exit__(None, None, None)


def test_draft_discovery_uses_the_shared_probe_and_identity_headers(monkeypatch):
    monkeypatch.delenv(_DRAFT_ENV_NAME, raising=False)
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["user_agent"] = request.headers.get("user-agent")
        seen["authorization"] = request.headers.get("authorization")
        seen["session"] = request.headers.get("x-opencode-session")
        return httpx.Response(200, json={"data": [{"id": "m1", "name": "M1"}]})

    models = discover_draft_models(
        protocol="openai-compatible",
        base_url="https://draft.test/v1",
        api_key_env=_DRAFT_ENV_NAME,
        key=_DRAFT_FORM_KEY,
        transport=httpx.MockTransport(handler),
    )

    assert models == [{"model": "m1", "name": "M1"}]
    assert seen == {
        "url": "https://draft.test/v1/models",
        "user_agent": "qianfan/0.1.0",
        "authorization": f"Bearer {_DRAFT_FORM_KEY}",
        "session": None,
    }


def test_draft_discovery_omits_authorization_without_any_key(monkeypatch):
    monkeypatch.delenv(_DRAFT_ENV_NAME, raising=False)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"data": [{"id": "m1", "name": "M1"}]})

    models = discover_draft_models(
        protocol="openai-compatible",
        base_url="https://draft.test/v1",
        api_key_env=_DRAFT_ENV_NAME,
        transport=httpx.MockTransport(handler),
    )

    assert len(requests) == 1
    request = requests[0]
    assert request.headers.get("authorization") is None
    assert request.method == "GET"
    assert str(request.url) == "https://draft.test/v1/models"
    assert models == [{"model": "m1", "name": "M1"}]


@pytest.mark.parametrize(
    "status, fragment",
    [(401, "认证失败"), (403, "认证失败"), (500, "获取模型目录失败"), (302, "重定向")],
)
def test_draft_discovery_http_errors_are_readable_and_never_echo_the_key(
    monkeypatch, status, fragment
):
    monkeypatch.delenv(_DRAFT_ENV_NAME, raising=False)

    def handler(request):
        return httpx.Response(status, headers={"location": "https://elsewhere.test/models"})

    with pytest.raises(ProviderDiscoveryError) as excinfo:
        discover_draft_models(
            protocol="openai-compatible",
            base_url="https://draft.test/v1",
            api_key_env=_DRAFT_ENV_NAME,
            key=_DRAFT_FORM_KEY,
            transport=httpx.MockTransport(handler),
        )
    message = str(excinfo.value)
    assert fragment in message
    assert _DRAFT_FORM_KEY not in message


def test_draft_discovery_timeout_non_json_and_oversized_errors_are_readable(
    monkeypatch,
):
    monkeypatch.delenv(_DRAFT_ENV_NAME, raising=False)

    def timeout_handler(request):
        raise httpx.TimeoutException("timed out")

    with pytest.raises(ProviderDiscoveryError, match="超时"):
        discover_draft_models(
            protocol="openai-compatible",
            base_url="https://draft.test/v1",
            api_key_env=_DRAFT_ENV_NAME,
            transport=httpx.MockTransport(timeout_handler),
        )

    def non_json_handler(request):
        return httpx.Response(200, text="<html>nope</html>")

    with pytest.raises(ProviderDiscoveryError, match="JSON"):
        discover_draft_models(
            protocol="openai-compatible",
            base_url="https://draft.test/v1",
            api_key_env=_DRAFT_ENV_NAME,
            transport=httpx.MockTransport(non_json_handler),
        )

    def oversized_handler(request):
        return httpx.Response(200, content=b"{" + b" " * DISCOVER_MAX_BYTES)

    with pytest.raises(ProviderDiscoveryError, match="大小上限"):
        discover_draft_models(
            protocol="openai-compatible",
            base_url="https://draft.test/v1",
            api_key_env=_DRAFT_ENV_NAME,
            transport=httpx.MockTransport(oversized_handler),
        )


def _provider(**overrides):
    body = {
        "id": "p",
        "name": "P",
        "protocol": "openai-compatible",
        "base_url": "https://api.test/v1",
    }
    body.update(overrides)
    return Provider(**body)


def test_discover_parses_the_openai_models_payload():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "m1"},
                    {"id": "m2", "name": "M2"},
                    {"id": "m1"},
                    "junk",
                ]
            },
        )

    models = discover_provider_models(
        _provider(), "sk-x", transport=httpx.MockTransport(handler)
    )

    assert models == [{"model": "m1", "name": "m1"}, {"model": "m2", "name": "M2"}]
    assert seen == {"url": "https://api.test/v1/models", "auth": "Bearer sk-x"}


def test_discover_without_a_key_sends_no_authorization_header():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"data": [{"id": "m1", "name": "M1"}]})

    models = discover_provider_models(
        _provider(), "", transport=httpx.MockTransport(handler)
    )

    assert len(requests) == 1
    request = requests[0]
    assert request.headers.get("authorization") is None
    assert request.method == "GET"
    assert str(request.url) == "https://api.test/v1/models"
    assert models == [{"model": "m1", "name": "M1"}]


@pytest.mark.parametrize(
    "status, fragment",
    [(401, "认证失败"), (403, "认证失败"), (500, "获取模型目录失败"), (302, "重定向")],
)
def test_discover_http_errors_are_readable_and_never_echo_the_key(status, fragment):
    def handler(request):
        return httpx.Response(status, headers={"location": "https://elsewhere.test/models"})

    with pytest.raises(ProviderDiscoveryError) as excinfo:
        discover_provider_models(
            _provider(), "sk-secret", transport=httpx.MockTransport(handler)
        )
    message = str(excinfo.value)
    assert fragment in message
    assert "sk-secret" not in message


def test_discover_timeout_and_network_errors_are_readable():
    def timeout_handler(request):
        raise httpx.TimeoutException("timed out")

    with pytest.raises(ProviderDiscoveryError, match="超时"):
        discover_provider_models(
            _provider(), "", transport=httpx.MockTransport(timeout_handler)
        )

    def connect_handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(ProviderDiscoveryError, match="无法连接"):
        discover_provider_models(
            _provider(), "", transport=httpx.MockTransport(connect_handler)
        )


def test_discover_rejects_oversized_non_json_and_wrong_shapes():
    def oversized_handler(request):
        return httpx.Response(200, content=b"{" + b" " * DISCOVER_MAX_BYTES)

    with pytest.raises(ProviderDiscoveryError, match="大小上限"):
        discover_provider_models(
            _provider(), "", transport=httpx.MockTransport(oversized_handler)
        )

    def non_json_handler(request):
        return httpx.Response(200, text="<html>nope</html>")

    with pytest.raises(ProviderDiscoveryError, match="JSON"):
        discover_provider_models(
            _provider(), "", transport=httpx.MockTransport(non_json_handler)
        )

    def wrong_shape_handler(request):
        return httpx.Response(200, json={"object": "list"})

    with pytest.raises(ProviderDiscoveryError, match="data 数组"):
        discover_provider_models(
            _provider(), "", transport=httpx.MockTransport(wrong_shape_handler)
        )


def test_discover_anthropic_protocol_is_refused_before_any_request():
    def handler(request):
        raise AssertionError("no request expected")

    with pytest.raises(ProviderDiscoveryError, match="协议暂不支持发现"):
        discover_provider_models(
            _provider(protocol=PROTOCOL_ANTHROPIC),
            "sk-x",
            transport=httpx.MockTransport(handler),
        )


# ── a key belongs to the provider and is shared by its entries ──
def test_provider_key_is_shared_by_its_entries(tmp_path, monkeypatch):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        _create_provider(client)
        first = client.post(
            "/api/providers/bailian/models", json={"model": "m1"}
        ).json()["data"]
        second = client.post(
            "/api/providers/bailian/models", json={"model": "m2"}
        ).json()["data"]

        saved = client.put("/api/providers/bailian", json={"key": SENTINEL})
        assert saved.status_code == 200
        assert SENTINEL not in saved.text
        card = next(
            p
            for p in client.get("/api/providers").json()["data"]["providers"]
            if p["id"] == "bailian"
        )
        assert card["key_set"] is True
        assert card["key_source"] == "pasted"
        assert SENTINEL not in client.get("/api/providers/bailian/models").text
        assert [
            m["id"]
            for m in client.get("/api/providers/bailian/models").json()["data"]["models"]
        ] == [first["id"], second["id"]]

        # Deleting one entry keeps the provider and its sibling.
        assert client.delete(f"/api/providers/bailian/models/{first['id']}").status_code == 200
        remaining = client.get("/api/providers/bailian/models").json()["data"]["models"]
        assert [m["id"] for m in remaining] == [second["id"]]
    finally:
        client.__exit__(None, None, None)


# ── A2 hard prerequisites: cache invalidation, total deadline, empty provider ──
class _CachedClient:
    model = "fake"

    def complete(self, messages, tools=None, **kwargs):
        return LLMResponse(content="done")


def test_provider_edits_and_key_rotation_invalidate_cached_clients(tmp_path, monkeypatch):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    settings = make_settings(tmp_path, use_mock_llm=False)
    made = []

    def factory(profile, key):
        made.append((profile.base_url, key))
        return _CachedClient()

    tm = make_manager(settings, None, llm_factory=factory)
    tm.models.add_provider(
        id="p1", name="P1", base_url="https://old.test/v1", api_key_env=_TEST_ENV_NAME
    )
    entry = tm.models.add_model("p1", model="m1")
    task_id = tm.create_task("t", "hi", model=entry.id)
    _wait_parked(tm, task_id)
    tm.llm_for_task_id(task_id)  # cache a client built for the old address
    before = len(made)

    tm.update_provider("p1", base_url="https://new.test/v1")
    tm.llm_for_task_id(task_id)
    assert len(made) == before + 1
    assert made[-1] == ("https://new.test/v1", "")

    # A key rotation through the provider card must rebuild the client too.
    tm.update_provider("p1", key=SENTINEL)
    tm.llm_for_task_id(task_id)
    assert made[-1] == ("https://new.test/v1", SENTINEL)

    # Deleting the provider cannot leave a cached client behind for its entry.
    tm.delete_provider("p1")
    with pytest.raises(RuntimeError, match="no longer exists"):
        tm.llm_for_task_id(task_id)


def test_discover_has_a_total_wall_clock_deadline(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "m1"}]})

    # First call computes the deadline; the first body chunk is already past it.
    ticks = iter([0.0, DISCOVER_TIMEOUT_SEC + 1.0])
    monkeypatch.setattr(
        model_store_module,
        "_monotonic",
        lambda: next(ticks, DISCOVER_TIMEOUT_SEC + 2.0),
    )

    with pytest.raises(ProviderDiscoveryError, match="超时"):
        discover_provider_models(
            _provider(), "", transport=httpx.MockTransport(handler)
        )


def test_delete_model_from_an_empty_provider_is_model_not_found(tmp_path):
    """A provider with no entries is unreachable via the API while the
    last-model invariant holds; the store answers "model not found" rather
    than inventing a second empty-provider branch."""
    settings = make_settings(tmp_path)
    store = ModelStore(settings, home_dir=tmp_path / "home")
    store.add_provider(id="empty", name="Empty", base_url="https://empty.test/v1")

    with pytest.raises(KeyError):
        store.delete_model("empty", "anything")


# ── 返工批次 1：Provider 创建带 key 的半成功回滚 ──
def test_provider_create_with_key_rolls_back_when_the_key_write_fails(tmp_path, monkeypatch):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        original_open = model_store_module.os.open

        def deny(*args, **kwargs):
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(model_store_module.os, "open", deny)

        refused = client.post(
            "/api/providers",
            json={
                "id": "bailian",
                "name": "Bailian",
                "base_url": "https://dashscope.test/v1",
                "api_key_env": _TEST_ENV_NAME,
                "key": SENTINEL,
            },
        )
        assert refused.status_code == 409
        assert SENTINEL not in refused.text

        # The half-created card is rolled back: the same id is free to retry.
        ids = {p["id"] for p in client.get("/api/providers").json()["data"]["providers"]}
        assert "bailian" not in ids

        monkeypatch.setattr(model_store_module.os, "open", original_open)
        created = _create_provider(client, key=SENTINEL)
        assert created["key_set"] is True
    finally:
        client.__exit__(None, None, None)


# ── PR B：两种协议都可创建 / 编辑 ──
def test_anthropic_provider_is_creatable_and_protocol_editable(tmp_path, monkeypatch):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        created = _create_provider(
            client,
            "claude",
            protocol=PROTOCOL_ANTHROPIC,
            base_url="https://api.anthropic.test/v1",
        )
        assert created["protocol"] == PROTOCOL_ANTHROPIC

        # Contract change: an explicit protocol=anthropic edit is a normal edit
        # now (A2 answered 400 "协议尚未实现").
        updated = client.put(
            "/api/providers/claude", json={"protocol": PROTOCOL_ANTHROPIC}
        )
        assert updated.status_code == 200
        assert updated.json()["data"]["protocol"] == PROTOCOL_ANTHROPIC

        unknown = client.put("/api/providers/claude", json={"protocol": "grpc"})
        assert unknown.status_code == 400
        assert "不支持" in unknown.json()["detail"]
    finally:
        client.__exit__(None, None, None)


# ── 返工批次 2（LOW-B）：非法 protocol 文案分两队 ──
def test_unknown_protocol_says_unsupported_not_pr_b(tmp_path):
    client, tm = _client(tmp_path)
    try:
        created = client.post(
            "/api/providers",
            json={
                "id": "grpc",
                "base_url": "https://grpc.test/v1",
                "protocol": "grpc",
            },
        )
        assert created.status_code == 400
        detail = created.json()["detail"]
        assert "不支持" in detail
        assert "PR B" not in detail

        _create_provider(client)
        updated = client.put("/api/providers/bailian", json={"protocol": "grpc"})
        assert updated.status_code == 400
        assert "不支持" in updated.json()["detail"]
        assert "PR B" not in updated.json()["detail"]
    finally:
        client.__exit__(None, None, None)


# ── PR B / D-36：采样参数走 Provider 与模型条目两级 ──
def test_sampling_params_round_trip_through_the_api(tmp_path, monkeypatch):
    monkeypatch.delenv(_TEST_ENV_NAME, raising=False)
    client, tm = _client(tmp_path)
    try:
        created = _create_provider(
            client,
            temperature=0.3,
            max_tokens=1024,
            thinking=False,
            reasoning_effort="low",
        )
        assert created["temperature"] == 0.3
        assert created["max_tokens"] == 1024
        assert created["thinking"] is False
        assert created["reasoning_effort"] == "low"

        entry = client.post(
            "/api/providers/bailian/models",
            json={"model": "qwen-max", "temperature": 0.9, "max_tokens": 2048},
        ).json()["data"]
        assert entry["temperature"] == 0.9
        assert entry["max_tokens"] == 2048

        updated = client.put(
            f"/api/providers/bailian/models/{entry['id']}",
            json={"temperature": 0.5, "reasoning_effort": "high"},
        )
        assert updated.status_code == 200
        assert updated.json()["data"]["temperature"] == 0.5
        assert updated.json()["data"]["reasoning_effort"] == "high"
        assert updated.json()["data"]["max_tokens"] == 2048

        stored = next(
            m
            for m in client.get("/api/providers/bailian/models").json()["data"]["models"]
            if m["id"] == entry["id"]
        )
        assert stored["temperature"] == 0.5
        assert stored["reasoning_effort"] == "high"

        # The runtime resolution carries the effective D-36 values
        # (entry override wins over the provider default).
        resolved = tm.models.resolve(entry["id"])
        assert resolved.temperature == 0.5
        assert resolved.max_tokens == 2048
    finally:
        client.__exit__(None, None, None)


def test_model_entry_put_validation_and_404s(tmp_path):
    client, tm = _client(tmp_path)
    try:
        _create_provider(client)
        entry = client.post(
            "/api/providers/bailian/models", json={"model": "qwen-max"}
        ).json()["data"]

        assert (
            client.put(
                f"/api/providers/bailian/models/{entry['id']}",
                json={"temperature": 3},
            ).status_code
            == 400
        )
        assert (
            client.put(
                "/api/providers/bailian/models/nope", json={"temperature": 0.5}
            ).status_code
            == 404
        )
        assert (
            client.put(
                "/api/providers/nope/models/nope", json={"temperature": 0.5}
            ).status_code
            == 404
        )
        # The failed validation did not change the stored entry.
        stored = next(
            m
            for m in client.get("/api/providers/bailian/models").json()["data"]["models"]
            if m["id"] == entry["id"]
        )
        assert stored["temperature"] is None
    finally:
        client.__exit__(None, None, None)


# ── PR #298 返工：API 侧的可运行性拒绝与参数清空 ──
def test_api_can_clear_sampling_params_to_the_fallback(tmp_path):
    client, tm = _client(tmp_path)
    try:
        _create_provider(client, temperature=0.3, max_tokens=1024, thinking=True)
        entry = client.post(
            "/api/providers/bailian/models",
            json={
                "model": "qwen-max",
                "temperature": 0.9,
                "max_tokens": 2048,
                "thinking": False,
            },
        ).json()["data"]

        cleared = client.put(
            f"/api/providers/bailian/models/{entry['id']}",
            json={"temperature": None, "max_tokens": None, "thinking": None},
        )
        assert cleared.status_code == 200
        data = cleared.json()["data"]
        assert data["temperature"] is None
        assert data["max_tokens"] is None
        assert data["thinking"] is None

        # Effective resolution falls back to the provider-level values.
        resolved = tm.models.resolve(entry["id"])
        assert resolved.temperature == 0.3
        assert resolved.max_tokens == 1024
        assert resolved.thinking is True

        # The provider-level parameters can be cleared the same way; omitting a
        # field still keeps it (only explicit null clears).
        provider = client.put(
            "/api/providers/bailian",
            json={"temperature": None, "max_tokens": None, "thinking": None},
        )
        assert provider.status_code == 200
        provider_data = provider.json()["data"]
        assert provider_data["temperature"] is None
        assert provider_data["max_tokens"] is None
        assert provider_data["thinking"] is None

        kept = client.put("/api/providers/bailian", json={"name": "Renamed"})
        assert kept.json()["data"]["temperature"] is None
        assert kept.json()["data"]["name"] == "Renamed"

        assert tm.models.resolve(entry["id"]).temperature is None
    finally:
        client.__exit__(None, None, None)


def test_anthropic_write_face_checks_params_at_api_level(tmp_path):
    client, tm = _client(tmp_path)
    try:
        refused = client.post(
            "/api/providers",
            json={
                "id": "claude",
                "base_url": "https://api.anthropic.test/v1",
                "protocol": PROTOCOL_ANTHROPIC,
                "thinking": True,
            },
        )
        assert refused.status_code == 400
        assert "thinking" in refused.json()["detail"]

        # openai-compatible cards may enable thinking ...
        _create_provider(client, thinking=True)
        # ... but switching protocol while it is set is a readable 400.
        blocked = client.put(
            "/api/providers/bailian", json={"protocol": PROTOCOL_ANTHROPIC}
        )
        assert blocked.status_code == 400
        assert "thinking" in blocked.json()["detail"]

        # Clearing thinking and switching in one request works.
        switched = client.put(
            "/api/providers/bailian",
            json={"thinking": None, "protocol": PROTOCOL_ANTHROPIC},
        )
        assert switched.status_code == 200
        assert switched.json()["data"]["protocol"] == PROTOCOL_ANTHROPIC

        entry = client.post(
            "/api/providers/bailian/models", json={"model": "claude-3"}
        ).json()["data"]
        assert (
            client.put(
                f"/api/providers/bailian/models/{entry['id']}",
                json={"thinking": True},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/providers/bailian/models",
                json={"model": "m2", "temperature": 1.2},
            ).status_code
            == 400
        )
        # temperature <= 1 is accepted for anthropic
        assert (
            client.post(
                "/api/providers/bailian/models",
                json={"model": "m3", "temperature": 0.9},
            ).status_code
            == 200
        )
    finally:
        client.__exit__(None, None, None)
