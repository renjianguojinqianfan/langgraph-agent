"""P1 item 5 / #271 — auth tests (fully offline).

Covers :class:`TokenIssuer` signing/verification/expiry and its fail-closed
constructor (D-45), the FastAPI integration: 401 without a token, login
issuance, Bearer-only REST, the two-endpoint ``?token=`` whitelist (D-46),
access log redaction (D-47), and the ``auth_enabled=false`` passthrough (zero
regression).
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from uvicorn.logging import AccessFormatter
from uvicorn.protocols.utils import get_path_with_query_string

from backend.core.llm.client import MockLLMClient
from backend.core.tools.registry import build_tools
from backend.main import app, create_app
from backend.services.auth import (
    TokenIssuer,
    auth_state_message,
    ensure_startup_auth_configured,
    query_token_allowed,
    verify_token,
)
from backend.services.event_bus import EventBus
from backend.services.model_store import ModelStore
from backend.services.persistence import Persistence
from backend.services.task_manager import TaskManager
from backend.tests.conftest import make_settings
from backend.utils.logging import (
    AccessLogRedactionFilter,
    install_access_log_redaction,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


# ── startup guard (#254 AC1, minimal) ──
@pytest.mark.parametrize(
    "token", ["", "   ", "changeme", "  changeme  ", "CHANGEME", " Changeme "]
)
def test_startup_refuses_enabled_auth_without_a_real_token(tmp_path, token):
    """A blank / placeholder token must fail loudly, not silently disable auth.

    ``AUTH_TOKEN=`` used to slip past the ``== "changeme"`` check; the issuer
    then fell back to the publicly documented ``changeme`` secret, and
    ``/auth/token`` accepted an empty password. The placeholder comparison is
    case- and whitespace-insensitive.
    """
    settings = make_settings(tmp_path, auth_enabled=True, auth_token=token)
    with pytest.raises(RuntimeError, match="auth_token"):
        ensure_startup_auth_configured(settings)


def test_startup_refuses_enabled_auth_when_token_is_unset(tmp_path):
    """No ``AUTH_TOKEN`` at all means the ``config.py`` placeholder is used."""
    settings = make_settings(tmp_path, auth_enabled=True)
    with pytest.raises(RuntimeError, match="auth_token"):
        ensure_startup_auth_configured(settings)


def test_startup_accepts_disabled_auth_and_a_real_token(tmp_path):
    ensure_startup_auth_configured(make_settings(tmp_path, auth_enabled=False, auth_token="changeme"))
    ensure_startup_auth_configured(make_settings(tmp_path, auth_enabled=True, auth_token="real-secret"))


def test_auth_state_message_reports_both_states(tmp_path):
    disabled = auth_state_message(make_settings(tmp_path, auth_enabled=False))
    enabled = auth_state_message(
        make_settings(tmp_path, auth_enabled=True, auth_token="real-secret")
    )
    assert "disabled" in disabled and "unauthenticated" in disabled
    assert "enabled" in enabled


def _import_main(tmp_path, **env_overrides) -> subprocess.CompletedProcess[str]:
    """Run the real ``import backend.main`` with the runtime dirs isolated."""
    env = {k: v for k, v in os.environ.items() if k not in ("AUTH_ENABLED", "AUTH_TOKEN")}
    env.update(
        {
            "DATA_DIR": str(tmp_path / "data"),
            "ARTIFACTS_DIR": str(tmp_path / "artifacts"),
            "TRACE_DIR": str(tmp_path / "traces"),
            "CHECKPOINT_DIR": str(tmp_path / "checkpoints"),
        }
    )
    env.update(env_overrides)
    return subprocess.run(
        [sys.executable, "-c", "import backend.main"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_import_refuses_empty_auth_token(tmp_path):
    """The real startup path: ``import backend.main`` must exit non-zero.

    A unit test on the guard can drift from the import-time wiring; this runs
    the actual module import with ``AUTH_ENABLED=true AUTH_TOKEN=`` in a child
    process (offline, no server socket).
    """
    result = _import_main(tmp_path, AUTH_ENABLED="true", AUTH_TOKEN="")
    assert result.returncode != 0, result.stdout + result.stderr
    assert "auth_token" in (result.stdout + result.stderr).lower()


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"AUTH_ENABLED": "true", "AUTH_TOKEN": "real-secret"}, "auth enabled"),
        ({"AUTH_ENABLED": "false", "AUTH_TOKEN": "changeme"}, "auth disabled"),
    ],
)
def test_import_logs_the_auth_state(tmp_path, env, expected):
    """The startup notice is wired to logging, not just a helper's return value."""
    result = _import_main(tmp_path, **env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert expected in (result.stdout + result.stderr)


# ── entrypoint wiring (D-45 / #271) ──
def test_create_app_refuses_enabled_auth_with_the_placeholder(tmp_path):
    """The test seam (create_app) runs the same entrypoint guard."""
    settings = make_settings(tmp_path, auth_enabled=True, auth_token="changeme")
    with pytest.raises(RuntimeError, match="auth_token"):
        create_app(settings)


def test_auth_disabled_app_state_has_no_issuer(tmp_path):
    """Off means None: no issuer is constructed just to sit unused (D-45)."""
    settings = make_settings(tmp_path, auth_enabled=False)
    guarded_app = create_app(settings)
    with TestClient(guarded_app, base_url="http://localhost") as client:
        assert client.app.state.auth is None
        assert client.get("/health").json()["auth_enabled"] is False


def test_auth_enabled_app_state_has_a_real_issuer(tmp_path):
    settings = make_settings(tmp_path, auth_enabled=True, auth_token="real-secret")
    guarded_app = create_app(settings)
    with TestClient(guarded_app, base_url="http://localhost") as client:
        assert isinstance(client.app.state.auth, TokenIssuer)


def test_cli_refuses_enabled_auth_with_the_placeholder(tmp_path, monkeypatch, capsys):
    """The qianfan launcher uses the same reusable guard before doing anything."""
    from backend import cli

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    settings = make_settings(
        tmp_path,
        auth_enabled=True,
        auth_token="changeme",
        frontend_dist=str(dist),
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    served: list = []

    code = cli.main(
        [],
        spawn=lambda *args: served.append(args),
    )

    assert code == 1
    assert served == []
    assert "auth_token" in capsys.readouterr().out


# ── TokenIssuer unit tests ──
def test_issue_and_verify():
    issuer = TokenIssuer("secret", ttl_sec=86400)
    token, expires_at = issuer.issue()
    assert token.count(".") == 2
    assert expires_at > time.time()
    assert issuer.verify(token) is True


def test_verify_rejects_tampered_token():
    issuer = TokenIssuer("secret", ttl_sec=86400)
    token, _ = issuer.issue()
    tampered = token[:-1] + ("a" if token[-1] != "a" else "b")
    assert issuer.verify(tampered) is False


def test_verify_rejects_expired_token(monkeypatch):
    from types import SimpleNamespace

    issuer = TokenIssuer("secret", ttl_sec=86400)
    real_now = time.time()
    token, _ = issuer.issue()
    assert issuer.verify(token) is True

    monkeypatch.setattr(
        "backend.services.auth.time", SimpleNamespace(time=lambda: real_now + 86401)
    )
    assert issuer.verify(token) is False


def test_verify_rejects_unregistered_token():
    issuer = TokenIssuer("secret", ttl_sec=86400)
    # A token signed with the same secret but never issued is rejected.
    other = TokenIssuer("secret", ttl_sec=86400)
    token, _ = other.issue()
    assert issuer.verify(token) is False


def test_verify_rejects_garbage():
    assert TokenIssuer("s").verify("not-a-token") is False
    assert TokenIssuer("s").verify("") is False


# ── TokenIssuer fail-closed (D-45 / #271) ──
@pytest.mark.parametrize("secret", ["", "   ", "changeme", "CHANGEME", " changeme "])
def test_token_issuer_refuses_empty_or_placeholder_secret(secret):
    """The constructor is the last line of defence after the startup guard."""
    with pytest.raises(ValueError, match="auth"):
        TokenIssuer(secret)


def test_token_issuer_accepts_a_real_secret_and_strips_whitespace():
    issuer = TokenIssuer("  real-secret  ")
    token, _ = issuer.issue()
    assert issuer.verify(token) is True


# ── API integration ──
def _make_client(tmp_path, auth_enabled, auth_token="secret"):
    settings = make_settings(
        tmp_path,
        auth_enabled=auth_enabled,
        auth_token=auth_token,
        auth_token_ttl_sec=86400,
    )
    eb = EventBus()
    persistence = Persistence(settings)
    mock = MockLLMClient(plan=["p"], final_answer="done")
    tm = TaskManager(
        settings,
        eb,
        persistence,
        llm_client=mock,
        tools=build_tools(settings),
        model_store=ModelStore(settings, home_dir=settings.data_path / "home"),
    )
    client = TestClient(app, base_url="http://localhost")
    client.__enter__()
    client.app.state.settings = settings
    client.app.state.event_bus = eb
    client.app.state.persistence = persistence
    client.app.state.task_manager = tm
    client.app.state.auth = TokenIssuer(settings.auth_token, settings.auth_token_ttl_sec)
    return client


@pytest.fixture
def auth_client(tmp_path):
    return _make_client(tmp_path, auth_enabled=True)


@pytest.fixture
def open_client(tmp_path):
    return _make_client(tmp_path, auth_enabled=False)


def test_auth_enabled_401_without_token(auth_client):
    r = auth_client.get("/api/tasks")
    assert r.status_code == 401


def test_auth_enabled_401_with_bad_token(auth_client):
    r = auth_client.get("/api/tasks", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_login_issues_token_and_bearer_works(auth_client):
    r = auth_client.post("/api/auth/token", json={"token": "secret"})
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    token = body["data"]["token"]
    assert token
    assert body["data"]["expires_at"]

    r = auth_client.get("/api/tasks", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200


def test_login_wrong_password_401(auth_client):
    r = auth_client.post("/api/auth/token", json={"token": "nope"})
    assert r.status_code == 401


def test_auth_disabled_passthrough(open_client):
    r = open_client.get("/api/tasks")
    assert r.status_code == 200
    # auth disabled still returns the {ok:true} placeholder shape.
    r = open_client.post("/api/auth/token", json={"token": "secret"})
    assert r.status_code == 200
    assert r.json()["data"]["ok"] is True


def _fake_auth_request(settings, issuer, path, method="GET"):
    from types import SimpleNamespace

    return SimpleNamespace(
        method=method,
        url=SimpleNamespace(path=path),
        app=SimpleNamespace(state=SimpleNamespace(settings=settings, auth=issuer)),
    )


def test_verify_token_query_whitelist_two_directions(tmp_path):
    """D-46: `?token=` only on the two browser-native GETs; REST is header-only."""
    from fastapi import HTTPException

    settings = make_settings(tmp_path, auth_enabled=True, auth_token="secret")
    issuer = TokenIssuer("secret", ttl_sec=86400)
    token, _ = issuer.issue()

    events = _fake_auth_request(settings, issuer, "/api/tasks/abc/events")
    download = _fake_auth_request(
        settings, issuer, "/api/tasks/abc/files/download"
    )
    assert verify_token(events, authorization=None, token=token) == token
    assert verify_token(download, authorization=None, token=token) == token

    # JSON endpoints, prefix tricks and non-GET requests all refuse the query.
    for path, method in (
        ("/api/tasks", "GET"),
        ("/api/tasks/abc", "GET"),
        ("/api/tasks/abc/events-extra", "GET"),
        ("/api/tasks/abc/events", "POST"),
    ):
        with pytest.raises(HTTPException) as exc:
            verify_token(
                _fake_auth_request(settings, issuer, path, method),
                authorization=None,
                token=token,
            )
        assert exc.value.status_code == 401

    # A malformed Authorization header does not fall back to ?token=.
    with pytest.raises(HTTPException) as exc:
        verify_token(events, authorization="Token abc", token=token)
    assert exc.value.status_code == 401

    # The Bearer header always wins over a (bad) query value.
    assert (
        verify_token(events, authorization=f"Bearer {token}", token="bad")
        == token
    )


def test_sse_without_token_401(auth_client):
    tid = auth_client.post(
        "/api/tasks", json={"input": "t"}, headers={"Authorization": f"Bearer {_login(auth_client)}"}
    ).json()["data"]["task_id"]
    r = auth_client.get(f"/api/tasks/{tid}/events")
    assert r.status_code == 401


def _login(client) -> str:
    return client.post("/api/auth/token", json={"token": "secret"}).json()["data"]["token"]


def test_health_reports_auth_enabled(tmp_path):
    with TestClient(app, base_url="http://localhost") as c:
        c.app.state.settings = make_settings(tmp_path, auth_enabled=True)
        r = c.get("/health")
        assert r.status_code == 200
        assert r.json()["auth_enabled"] is True


# ── query-token whitelist at the HTTP layer (D-46 / #271) ──
def test_json_endpoint_rejects_query_token(auth_client):
    """A JSON endpoint ignores ?token= entirely; only Bearer authenticates."""
    token = _login(auth_client)
    r = auth_client.get("/api/tasks", params={"token": token})
    assert r.status_code == 401
    # The same valid token works through the REST contract.
    r = auth_client.get("/api/tasks", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200


def test_sse_accepts_query_token(auth_client):
    """EventSource cannot set headers, so /events keeps ?token= (D-46)."""
    token = _login(auth_client)
    tid = auth_client.post(
        "/api/tasks",
        json={"input": "t"},
        headers={"Authorization": f"Bearer {token}"},
    ).json()["data"]["task_id"]

    with auth_client.stream(
        "GET", f"/api/tasks/{tid}/events", params={"token": token}
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")


def test_download_accepts_query_token(auth_client, tmp_path):
    """`<a href>` navigation cannot set headers either — download keeps it."""
    token = _login(auth_client)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "hello.txt").write_text("hello-download", encoding="utf-8")
    tid = auth_client.post(
        "/api/tasks",
        json={"input": "t", "workspace": str(workspace)},
        headers={"Authorization": f"Bearer {token}"},
    ).json()["data"]["task_id"]

    r = auth_client.get(
        f"/api/tasks/{tid}/files/download",
        params={"path": "hello.txt", "token": token},
    )
    assert r.status_code == 200
    assert r.text == "hello-download"

    # Without any credential the same download is a 401.
    assert (
        auth_client.get(
            f"/api/tasks/{tid}/files/download", params={"path": "hello.txt"}
        ).status_code
        == 401
    )


# ── access log redaction (D-47 / #271) ──
def _access_log_record(args):
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        args,
        None,
    )


def test_access_log_filter_redacts_the_token_query_only():
    record = _access_log_record(
        (
            "127.0.0.1:1",
            "GET",
            "/api/tasks/x/events?token=SEKRET&a=1",
            "1.1",
            200,
        )
    )
    assert AccessLogRedactionFilter().filter(record) is True
    message = record.getMessage()
    assert "SEKRET" not in message
    assert "token=***" in message
    assert "&a=1" in message


def test_access_log_filter_leaves_clean_paths_alone():
    args = ("127.0.0.1:1", "GET", "/api/tasks?dir=current", "1.1", 200)
    record = _access_log_record(args)
    AccessLogRedactionFilter().filter(record)
    assert record.args == args


def test_access_log_install_is_idempotent():
    first = install_access_log_redaction()
    second = install_access_log_redaction()
    assert first is second
    logger = logging.getLogger("uvicorn.access")
    assert sum(
        isinstance(item, AccessLogRedactionFilter) for item in logger.filters
    ) == 1


def test_access_log_chain_redacts_and_keeps_other_query_params(caplog):
    """A real logging call through uvicorn.access must never emit the secret."""
    install_access_log_redaction()
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d',
            "127.0.0.1:1",
            "GET",
            "/api/tasks/x/files/download?path=a&token=SEKRET",
            "1.1",
            200,
        )
    assert "SEKRET" not in caplog.text
    assert "token=***" in caplog.text
    assert "path=a" in caplog.text


def test_access_log_filter_does_not_touch_other_loggers(caplog):
    with caplog.at_level(logging.INFO, logger="agent.other"):
        logging.getLogger("agent.other").info("query?token=SEKRET&a=1")
    assert "SEKRET" in caplog.text


# ── H1 (#271 返工): URL-encoded parameter names must not bypass redaction ──
@pytest.mark.parametrize(
    "path",
    [
        "/api/tasks/x/events?%74oken=SEKRET&a=1",
        "/api/tasks/x/events?%54OKEN=SEKRET&a=1",
        "/api/tasks/x/events?a=1&%74oken=SEKRET",
        "/api/tasks/x/events?token=SEKRET&token=OTHER&a=1",
        "/api/tasks/x/events?%74%6Fken=SEKRET",
        "/api/tasks/x/files/download?path=a&%74oken=SEKRET",
    ],
)
def test_access_log_filter_redacts_encoded_token_names(path):
    record = _access_log_record(("127.0.0.1:1", "GET", path, "1.1", 200))
    AccessLogRedactionFilter().filter(record)
    message = record.getMessage()
    assert "SEKRET" not in message
    assert "OTHER" not in message
    assert "***" in message
    if "a=1" in path:
        assert "a=1" in message


def test_access_log_filter_keeps_other_params_and_bare_token():
    path = "/api/tasks?%61=1&tokenizer=SEKRET&token"
    record = _access_log_record(("127.0.0.1:1", "GET", path, "1.1", 200))
    AccessLogRedactionFilter().filter(record)
    # tokenizer is not the token parameter; a bare token has no value to leak.
    assert record.getMessage() == (
        '127.0.0.1:1 - "GET /api/tasks?%61=1&tokenizer=SEKRET&token HTTP/1.1" 200'
    )


def test_access_log_filter_clean_path_is_byte_identical():
    args = (
        "127.0.0.1:1",
        "GET",
        "/api/tasks/x/events?%74okenizer=SEKRET&a=1",
        "1.1",
        200,
    )
    record = _access_log_record(args)
    AccessLogRedactionFilter().filter(record)
    assert record.args == args


def test_access_log_filter_handles_uvicorns_real_path_shape_and_formatter():
    """L2: uvicorn produces args via get_path_with_query_string + AccessFormatter."""
    scope = {
        "path": "/api/tasks/abc/files/download",
        "query_string": b"%74oken=SEKRET&path=a",
        "root_path": "",
    }
    full_path = get_path_with_query_string(scope)
    assert full_path == "/api/tasks/abc/files/download?%74oken=SEKRET&path=a"

    record = _access_log_record(
        ("127.0.0.1:1", "GET", full_path, "1.1", 200)
    )
    AccessLogRedactionFilter().filter(record)
    output = AccessFormatter(
        '%(client_addr)s - "%(request_line)s" %(status_code)s'
    ).formatMessage(record)
    assert "SEKRET" not in output
    assert "***" in output
    assert "path=a" in output


# ── L1 (#271 返工): whitelist boundary evidence ──
def test_verify_token_whitelist_boundaries(tmp_path):
    from fastapi import HTTPException

    settings = make_settings(tmp_path, auth_enabled=True, auth_token="secret")
    issuer = TokenIssuer("secret", ttl_sec=86400)
    token, _ = issuer.issue()
    events = _fake_auth_request(settings, issuer, "/api/tasks/abc/events")

    # Anchored matches only: trailing slash / extra segment / HEAD / empty
    # Bearer header all refuse the query parameter.
    for path, method in (
        ("/api/tasks/abc/events/", "GET"),
        ("/api/tasks/abc/events/extra", "GET"),
        ("/api/tasks/abc/files/download/", "GET"),
        ("/api/tasks//events", "GET"),
        ("/api/tasks/abc/events", "HEAD"),
    ):
        with pytest.raises(HTTPException) as exc:
            verify_token(
                _fake_auth_request(settings, issuer, path, method),
                authorization=None,
                token=token,
            )
        assert exc.value.status_code == 401

    # "Bearer " with no value is a present-but-empty header: no query fallback.
    with pytest.raises(HTTPException) as exc:
        verify_token(events, authorization="Bearer ", token=token)
    assert exc.value.status_code == 401
    assert query_token_allowed("GET", "/api/tasks/abc/events") is True
    assert query_token_allowed("GET", "/api/tasks/abc/events/") is False


def test_events_duplicate_query_tokens_never_bypass(auth_client):
    token = _login(auth_client)
    tid = auth_client.post(
        "/api/tasks",
        json={"input": "t"},
        headers={"Authorization": f"Bearer {token}"},
    ).json()["data"]["task_id"]
    with auth_client.stream(
        "GET",
        f"/api/tasks/{tid}/events",
        params=[("token", "bad"), ("token", "also-bad")],
    ) as response:
        assert response.status_code == 401


# ── L4 (#271 返工): login password comparison strips like the issuer/guard ──
def test_login_password_is_compared_after_stripping(tmp_path):
    client = _make_client(
        tmp_path, auth_enabled=True, auth_token="  real-secret  "
    )
    r = client.post("/api/auth/token", json={"token": "real-secret"})
    assert r.status_code == 200
    r = client.post("/api/auth/token", json={"token": "  real-secret  "})
    assert r.status_code == 200
    r = client.post("/api/auth/token", json={"token": "nope"})
    assert r.status_code == 401
