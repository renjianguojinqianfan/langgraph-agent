"""Application settings loaded from environment variables or the root .env file.

Business code must use get_settings(); relative paths resolve against PROJECT_ROOT.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, List

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Startup refuses this placeholder when authentication is enabled.
PLACEHOLDER_AUTH_TOKEN = "changeme"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    llm_provider: str = "deepseek"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_request_timeout_sec: int = 90
    use_mock_llm: bool = False
    mock_llm_script_path: str = ""

    max_steps: int = 15

    # plugins.json takes priority; this field is only the file-missing fallback.
    plugins_preset: str = "full"

    sandbox_timeout: int = 30
    bash_path: str = ""
    pwsh_path: str = ""

    search_provider: str = "duckduckgo"
    serpapi_key: str = ""
    exa_api_key: str = ""

    data_dir: str = "data"
    artifacts_dir: str = "data/artifacts"

    context_token_budget: int = 32000
    context_keep_recent: int = 10
    context_max_messages: int = 0
    context_compress_strategy: str = "truncate"
    context_summary_max_tokens: int = 300

    context_inject_enabled: bool = True
    context_inject_skills_budget: int = 4000

    context_evict_enabled: bool = True
    context_evict_threshold_chars: int = 4000
    context_evict_protect_recent: int = 10
    context_evict_head_chars: int = 800
    context_evict_tail_chars: int = 400

    trace_enabled: bool = True
    trace_dir: str = "data/traces"

    policy_rules: str = "[]"

    subagent_enabled: bool = True
    subagent_max_concurrency: int = 2
    subagent_timeout_sec: int = 120

    auth_enabled: bool = False
    auth_token: str = PLACEHOLDER_AUTH_TOKEN
    auth_token_ttl_sec: int = 86400

    mcp_enabled: bool = True
    mcp_servers: str = "[]"
    mcp_timeout_sec: float = 30.0
    mcp_connect_timeout_sec: float = 15.0

    checkpoint_enabled: bool = True
    checkpoint_dir: str = ""

    changes_dir: str = ""

    host: str = "127.0.0.1"
    port: int = 8000
    single_backend_guard_enabled: bool = True
    frontend_dist: str = "frontend/dist"
    cors_origins: str = (
        "http://127.0.0.1:8000,http://localhost:8000,"
        "http://127.0.0.1:5173,http://localhost:5173"
    )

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
        p = Path(self.checkpoint_dir)
        if not self.checkpoint_dir or not p.is_absolute():
            p = self.data_path / "checkpoints"
        return p

    @property
    def changes_path(self) -> Path:
        """Round-change sidecar directory; relative paths resolve against PROJECT_ROOT.

        It contains raw file contents, stays under local data/, and is never exposed by an API.
        """
        if not self.changes_dir:
            return self.data_path / "changes"
        p = Path(self.changes_dir)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p

    @staticmethod
    def _parse_json_list(raw: str, default: List[Any]) -> List[Any]:
        if not raw or not str(raw).strip():
            return list(default)
        try:
            data = json.loads(str(raw))
            return data if isinstance(data, list) else list(default)
        except Exception:
            return list(default)

    @property
    def mcp_servers_list(self) -> List[dict]:
        return self._parse_json_list(self.mcp_servers, [])

    @property
    def policy_rules_list(self) -> List[Any]:
        """Parse the policy rule array without filtering entries.

        Invalid entries belong to policy._compile so they remain visible as warnings.
        """
        return self._parse_json_list(self.policy_rules, [])

    @property
    def cors_origin_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        for name in ("127.0.0.1", "localhost"):
            own = f"http://{name}:{self.port}"
            if own not in origins:
                origins.append(own)
        return origins


# The local-only security model permits only loopback listeners.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def ensure_loopback_host(settings: Settings) -> None:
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
    return Settings()


def reset_settings() -> None:
    get_settings.cache_clear()
