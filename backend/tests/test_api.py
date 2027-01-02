"""API-layer tests using FastAPI's ``TestClient``.

The default :class:`TaskManager` is replaced with one driven by a
:class:`MockLLMClient` so every endpoint runs fully offline. Covers:

* ``POST /api/tasks`` create + unified envelope;
* ``GET /api/tasks`` list + ``GET /api/tasks/{id}`` query;
* ``POST /api/tasks/{id}/stop`` interrupt;
* ``GET /api/tasks/{id}/events`` SSE stream emitting events (tested via the
  ``sse_response`` generator the route uses, with a disconnected request so it
  terminates immediately after replaying buffered events — no network, no hang).
"""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from backend.api.sse import sse_response
from backend.core.llm.client import LLMResponse, MockLLMClient
from backend.core.tools.registry import build_tools
from backend.main import app
from backend.services.event_bus import EventBus
from backend.services.model_store import ModelStore
from backend.services.persistence import Persistence
from backend.services.task_manager import TaskManager
from backend.tests.conftest import make_manager, make_settings


class _FakeRequest:
    """A request that reports itself disconnected so the SSE generator exits
    right after the replay buffer (no 15s idle wait on the client side)."""

    async def is_disconnected(self):
        return True


class _BlockingLLM(MockLLMClient):
    def __init__(self) -> None:
        super().__init__(final_answer="finished")
        self.entered = threading.Event()
        self.release = threading.Event()

    def _complete(self, messages, tools=None, *, session_id="", **kwargs):
        self.entered.set()
        if not self.release.wait(10):
            raise TimeoutError("test did not release the blocking LLM")
        return LLMResponse(content=self.final_answer)


@pytest.fixture
def client(tmp_path):
    settings = make_settings(tmp_path)
    eb = EventBus()
    persistence = Persistence(settings)
    mock = MockLLMClient(
        plan=["Create a file"],
        tool_calls=[
            {
                "id": "c1",
                "name": "write",
                "arguments": {"path": "api_out.txt", "content": "via api"},
            }
        ],
        final_answer="Created api_out.txt.",
    )
    tm = TaskManager(
        settings,
        eb,
        persistence,
        llm_client=mock,
        tools=build_tools(settings),
        default_workspace=settings.artifacts_path,
        model_store=ModelStore(settings, home_dir=settings.data_path / "home"),
    )

    with TestClient(app, base_url="http://localhost") as test_client:
        # Inject offline, deterministic components.
        test_client.app.state.settings = settings
        test_client.app.state.event_bus = eb
        test_client.app.state.persistence = persistence
        test_client.app.state.task_manager = tm
        yield test_client


def _wait_done(test_client, task_id, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = test_client.get(f"/api/tasks/{task_id}")
        status = r.json()["data"]["status"]
        if status in ("INTERRUPTED", "FAILED"):
            return status
        time.sleep(0.05)
    return "TIMEOUT"


def test_create_task_returns_envelope_with_task_id(client):
    r = client.post("/api/tasks", json={"input": "write a file via api"})
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert "task_id" in body["data"]
    assert body["message"] == "ok"


def test_create_task_rejects_empty_input(client):
    r = client.post("/api/tasks", json={"input": "   "})
    assert r.status_code == 400


def test_get_task_returns_full_task(client):
    tid = client.post("/api/tasks", json={"input": "write a file via api"}).json()["data"]["task_id"]
    r = client.get(f"/api/tasks/{tid}")
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert body["data"]["id"] == tid
    assert "status" in body["data"]


def test_get_unknown_task_returns_404(client):
    r = client.get("/api/tasks/nope")
    assert r.status_code == 404


def test_list_tasks_envelope(client):
    created = client.post("/api/tasks", json={"input": "task one"})
    task_id = created.json()["data"]["task_id"]
    r = client.get("/api/tasks", params={"dir": "all"})
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert isinstance(body["data"]["tasks"], list)
    assert task_id in {task["id"] for task in body["data"]["tasks"]}


def test_stop_task_interrupts(tmp_path, monkeypatch):
    settings = make_settings(tmp_path)
    eb = EventBus()
    persistence = Persistence(settings)
    blocking = _BlockingLLM()
    tm = make_manager(settings, blocking, event_bus=eb, persistence=persistence)

    with TestClient(app, base_url="http://localhost") as client:
        monkeypatch.setattr(client.app.state, "settings", settings)
        monkeypatch.setattr(client.app.state, "event_bus", eb)
        monkeypatch.setattr(client.app.state, "persistence", persistence)
        monkeypatch.setattr(client.app.state, "task_manager", tm)
        tid = client.post("/api/tasks", json={"input": "long task"}).json()["data"]["task_id"]
        try:
            assert blocking.entered.wait(10), "task never entered the LLM call"
            r = client.post(f"/api/tasks/{tid}/stop")
            assert r.status_code == 200
            body = r.json()
            assert body["code"] == 0
            assert body["data"]["ok"] is True
            stopped = client.get(f"/api/tasks/{tid}").json()["data"]
            assert stopped["status"] == "INTERRUPTED"
            assert stopped["stop_reason"] == "user_stop"
        finally:
            blocking.release.set()

        assert tm.wait_for_idle(timeout=10)
        task = client.get(f"/api/tasks/{tid}").json()["data"]
        assert task["status"] == "INTERRUPTED"
        interrupts = [event for event in eb.replay(tid) if event["type"] == "task_interrupted"]
        assert interrupts
        assert interrupts[-1]["data"]["stop_reason"] == "user_stop"


def test_stop_unknown_task_returns_404(client):
    r = client.post("/api/tasks/nope/stop")
    assert r.status_code == 404


def test_sse_response_emits_replayed_event_frames(client):
    tid = client.post("/api/tasks", json={"input": "write a file via api"}).json()["data"]["task_id"]
    assert _wait_done(client, tid) == "INTERRUPTED"

    eb = client.app.state.event_bus

    # The TestClient fixture leaves a running event loop in the main thread, so
    # calling asyncio.run() here raises "cannot be called from a running event
    # loop". Drive the async SSE generator from a dedicated worker thread that
    # owns its own loop instead. sse_response is also constructed inside that
    # thread so its internal asyncio.Queue binds to the same loop.
    import asyncio as _asyncio
    import threading as _threading

    result: dict = {}

    def _run() -> None:
        async def _collect():
            frames = []
            # sse_response() returns a StreamingResponse; iterate its async
            # body_iterator to pull the SSE frames.
            agen = sse_response(tid, eb, _FakeRequest()).body_iterator
            for _ in range(100):
                try:
                    frame = await agen.__anext__()
                except StopAsyncIteration:
                    break
                frames.append(frame)
                if "final_answer" in frame or "task_interrupted" in frame:
                    break
            return frames

        result["frames"] = _asyncio.run(_collect())

    t = _threading.Thread(target=_run)
    t.start()
    t.join(timeout=30)
    assert not t.is_alive(), "SSE frame collection timed out"
    frames = result["frames"]

    joined = "".join(frames)
    assert "event: task_created" in joined
    assert "event: final_answer" in joined or "event: task_completed" in joined
    # Frames must follow the SSE wire format.
    assert joined.startswith("event: ")


def test_one_tool_round_emits_the_expected_event_sequence(client):
    """S0 baseline (#327): the full event order a one-tool round emits today.

    This is the replay sequence the SSE faces consume. Later kernel slices may
    change it, but only deliberately and with this assertion updated in the
    same change — not as a side effect of restructuring the loop.
    """
    tid = client.post(
        "/api/tasks", json={"input": "write a file via api"}
    ).json()["data"]["task_id"]
    assert _wait_done(client, tid) == "INTERRUPTED"

    types = [e["type"] for e in client.app.state.event_bus.replay(tid)]
    assert types == [
        "task_created",
        "step_start",
        "llm_call",
        "tool_call",
        "tool_result",
        "step_start",
        "llm_call",
        "final_answer",
        "task_interrupted",
    ]


def test_sse_route_is_registered(client):
    # FastAPI 0.162 keeps included routers nested instead of flattening them
    # into ``app.routes``; the OpenAPI document is the public registration
    # surface and does not depend on that internal representation.
    assert "/api/tasks/{task_id}/events" in app.openapi()["paths"]


def test_health_endpoint_reports_status(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
