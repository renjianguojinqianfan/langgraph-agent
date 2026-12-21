"""Application settings loaded from environment / .env file.

All business code must obtain configuration through :func:`get_settings`
rather than reading environment variables directly. Never hard-code keys or
paths here; override them through ``.env`` (see ``.env.example``).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, List

from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root = parent directory of this file's package (langgraph-agent/).
PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: The documented placeholder auth token. It is not a usable secret: an
#: entrypoint with ``auth_enabled=true`` refuses to start while it is in place
#: (:func:`backend.services.auth.ensure_startup_auth_configured`, #254).
PLACEHOLDER_AUTH_TOKEN = "changeme"


class Settings(BaseSettings):
    """Typed application configuration.

    Values are resolved from environment variables or a ``.env`` file located
    at the project root. Relative ``data_dir`` / ``artifacts_dir`` paths are
    resolved against :data:`PROJECT_ROOT` so the app behaves identically
    regardless of the current working directory.
    """

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ── LLM ──
    llm_provider: str = "deepseek"  # deepseek (only built-in preset) | custom host via base_url
    llm_base_url: str = ""  # 空 -> factory 回退到 DeepSeek preset
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_request_timeout_sec: int = 90  # per-request wall clock (SDK default 600s ate live budgets, #13)
    use_mock_llm: bool = False  # when True, an offline MockLLMClient is used
    mock_llm_script_path: str = ""  # #108: JSON script for the offline mock (empty / unreadable -> built-in demo script)

    # ── Agent / orchestration ──
    max_steps: int = 15  # max agent LLM calls per round (P0-1; #139 resets per round)

    # ── Capability packages / presets (#67; global, restart to apply) ──
    # Saved config: data/plugins.json (settings page / PUT /api/plugins).
    # This env/field is only the fallback when that file is missing (P4-1
    # compatibility); a CLI --preset wins for one run. full = pre-#67
    # behaviour; minimal = files+shell; research = files+shell+skills+
    # web-search+subagent+mcp. Unknown preset / package ids fail startup.
    plugins_preset: str = "full"

    # ── Shell tool ──
    sandbox_timeout: int = 30  # default wall-clock seconds for one shell command
    bash_path: str = ""  # explicit Git Bash executable; empty = Git install dir, then PATH
    pwsh_path: str = ""  # explicit PowerShell 7 executable; empty = PATH, then install roots

    # ── Web search ──
    search_provider: str = "duckduckgo"  # duckduckgo | serpapi | exa
    serpapi_key: str = ""
    exa_api_key: str = ""  # injected via EXA_API_KEY; keep .env empty (AGENTS.md「密钥」)

    # ── Persistence paths (relative to PROJECT_ROOT unless absolute) ──
    data_dir: str = "data"
    artifacts_dir: str = "data/artifacts"

    # ── Context compression (P0 item 1) ──
    context_token_budget: int = 32000  # fallback estimated tokens; explicit env wins over the model-derived floor(window*0.8) (#362c). CJK-calibrated estimator: ASCII 4 chars/token, non-ASCII >=1 token/char
    context_keep_recent: int = 10  # keep the most recent N raw messages when compressing
    context_max_messages: int = 0  # 0 = only token-triggered; >0 also triggers by message count
    context_compress_strategy: str = "truncate"  # truncate | summarize; data/runtime.json wins (settings page)
    context_summary_max_tokens: int = 300  # only used by the `summarize` strategy

    # ── Context injection (P1-A′, context family sub-prefix) ──
    context_inject_enabled: bool = True  # master switch: AGENTS.md + skills + env facts into system
    context_inject_skills_budget: int = 4000  # chars; drop whole cards from the tail when over

    # ── Tool-result eviction (T1.4, context family sub-prefix) ──
    context_evict_enabled: bool = True  # false = pre-T1.4 behaviour (no eviction)
    context_evict_threshold_chars: int = 4000  # evict a single tool message longer than this
    context_evict_protect_recent: int = 10  # never evict the most recent N messages (positional)
    context_evict_head_chars: int = 800  # head preview kept inside the placeholder
    context_evict_tail_chars: int = 400  # tail preview kept inside the placeholder

    # ── Trace (P0 item 4) ──
    trace_enabled: bool = True
    trace_dir: str = "data/traces"

    # ── Danger policy (S2: settings rule table + one hook) ──
    # JSON array of {"tool": name-or-glob, "pattern"?: regex, "reason"?: text}.
    # Empty = nothing is blocked (byte-identical to the pre-S2 behaviour).
    policy_rules: str = "[]"

    # ── Sub-agent (P1 item 2) ──
    subagent_enabled: bool = True  # master switch
    subagent_max_concurrency: int = 2  # thread-pool parallelism (1 = serial)
    subagent_timeout_sec: int = 120  # single subtask timeout

    # ── Auth (P1 item 5, disabled for local demo) ──
    auth_enabled: bool = False
    auth_token: str = PLACEHOLDER_AUTH_TOKEN
    auth_token_ttl_sec: int = 86400  # issued token lifetime

    # ── MCP client (P2 item 1) ──
    mcp_enabled: bool = True  # master switch (false -> zero MCP tools / subprocesses)
    mcp_servers: str = "[]"  # JSON array: [{name, command, args[], env{}, enabled, cwd?, transport?, url?}]
    mcp_timeout_sec: float = 30.0  # single call_tool timeout
    mcp_connect_timeout_sec: float = 15.0  # initialize + list_tools timeout per server

    # ── Checkpoints (spec Issue #4: durable state for stop/resume) ──
    checkpoint_enabled: bool = True  # master switch (false -> no saver mounted)
    checkpoint_dir: str = ""  # "" -> <data_dir>/checkpoints

    # ── Round changes (#343: write/edit review sidecars) ──
    changes_dir: str = ""  # "" -> <data_dir>/changes

    # ── Server ──
    # This chapter is local-only: loopback listener + the app's own origins.
    host: str = "127.0.0.1"
    port: int = 8000
    #: D-42 / #259: startup single-backend guard. Tests and embedded runs must
    #: disable it explicitly (conftest test factory does); production keeps it
    #: on and never relies on detecting the test runner.
    single_backend_guard_enabled: bool = True
    # Built frontend served by `qianfan` (ADR 0010); relative to PROJECT_ROOT.
    frontend_dist: str = "frontend/dist"
    cors_origins: str = (
        "http://127.0.0.1:8000,http://localhost:8000,"
        "http://127.0.0.1:5173,http://localhost:5173"
    )  # comma separated: app origin + Vite dev server

    # ── Derived absolute paths ──
    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p

    @property
    def artifacts_path(self) -> Path:
        p = Path(self.artifacts_dir)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p

    @property
    def frontend_dist_path(self) -> Path:
        p = Path(self.frontend_dist)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p

    @property
    def trace_path(self) -> Path:
        p = Path(self.trace_dir)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p

    @property
    def checkpoint_path(self) -> Path:
        """Checkpoint store directory (defaults under ``data_path``)."""
        p = Path(self.checkpoint_dir)
        if not self.checkpoint_dir or not p.is_absolute():
            p = self.data_path / "checkpoints"
        return p

    @property
    def changes_path(self) -> Path:
        """Round-change sidecar directory (defaults under ``data_path``).

        A non-empty relative value resolves against ``PROJECT_ROOT`` like every
        other path setting (``.env.example`` documents that contract); an empty
        value means ``<data_dir>/changes``. Sidecars contain raw file contents
        (possibly secrets): the directory stays in the local ``data/`` tree and
        is never exposed by an API.
        """
        if not self.changes_dir:
            return self.data_path / "changes"
        p = Path(self.changes_dir)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p

    @staticmethod
    def _parse_json_list(raw: str, default: List[Any]) -> List[Any]:
        """Parse a JSON-array string field, falling back to ``default``."""
        if not raw or not str(raw).strip():
            return list(default)
        try:
            data = json.loads(str(raw))
            return data if isinstance(data, list) else list(default)
        except Exception:
            return list(default)

    @property
    def mcp_servers_list(self) -> List[dict]:
        """``mcp_servers`` as a parsed list of dicts (invalid JSON -> [])."""
        return self._parse_json_list(self.mcp_servers, [])

    @property
    def policy_rules_list(self) -> List[Any]:
        """``policy_rules`` as the parsed JSON array (#136).

        **只解析，不筛条目**：非对象条目的处置权归消费者
        （``core/agent/policy.py`` 的 ``_compile``，它 warning 后作废那一条）——在配置层
        悄悄滤掉，正好让写坏的条目在唯一能报出来的地方看不见（#136 独立评审 R1）。
        坏 JSON / 非数组仍按 ``_parse_json_list`` 的老口径回退 ``[]``。
        """
        return self._parse_json_list(self.policy_rules, [])

    @property
    def cors_origin_list(self) -> list[str]:
        # Audit F6: only an explicit "*" is a wildcard. Clearing the list means
        # "the app's own origins only", never "everyone".
        if self.cors_origins.strip() == "*":
            return ["*"]
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        # The app's own origin follows the configured port (start.py exports
        # PORT), so `--port 9000` does not silently lock its own page out.
        for name in ("127.0.0.1", "localhost"):
            own = f"http://{name}:{self.port}"
            if own not in origins:
                origins.append(own)
        return origins


#: D-43 / #259: the only hosts this chapter may bind. Everything else is
#: refused at startup with a readable reason instead of silently listening on
#: an interface the security model does not cover (ADR 0010 decision 6).
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def ensure_loopback_host(settings: Settings) -> None:
    """Refuse a non-loopback `host` at startup (#259 D-43).

    The chapter is local-only: the Host check, CORS own-origin list and the
    "not a security boundary" posture all assume a loopback listener. A
    `host=0.0.0.0` would expose every endpoint (including pasted model keys'
    call paths) to the LAN while those assumptions still say localhost.
    """
    host = str(getattr(settings, "host", "") or "").strip().lower()
    if host in LOOPBACK_HOSTS:
        return
    raise RuntimeError(
        f"host={host!r} 不是本机回环地址；本章只支持本机访问"
        "（127.0.0.1 / localhost / ::1）。远程访问不在本章范围，"
        "请把 host 改回 127.0.0.1。"
    )


@lru_cache
def get_settings() -> Settings:
    """Return the cached :class:`Settings` singleton."""
    return Settings()


def reset_settings() -> None:
    """Clear the cached settings (used by tests to re-read overrides)."""
    get_settings.cache_clear()
