
"""Model providers, model catalog and credentials.

models.json schema v2 contains providers, model entries and a default entry id.
Version 1 and older schemas are refused without modifying the file. ResolvedModel
inherits provider defaults unless an entry overrides them. Pasted keys live in
~/.qianfan/credentials.json outside the repository; API responses expose only
key_set and key_source.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from ..config import Settings
from ..core.llm.identity import QIANFAN_USER_AGENT
from ..core.llm.protocols import (
    IMPLEMENTED_PROTOCOLS,
    PROTOCOL_OPENAI,
    SUPPORTED_PROTOCOLS,
)
from ..core.llm.protocols import PROTOCOL_ANTHROPIC as PROTOCOL_ANTHROPIC  # re-exported
from ..utils.logging import get_logger

logger = get_logger("models")

DEFAULT_MODEL_ID = "default"
_DEEPSEEK_FALLBACK = "https://api.deepseek.com/v1"

SCHEMA_VERSION = 2

PROVIDER_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

DISCOVER_TIMEOUT_SEC = 10.0
DISCOVER_MAX_BYTES = 1_000_000
_DISCOVERY_UNSUPPORTED_PROTOCOL = (
    "协议暂不支持发现：当前只有 OpenAI 兼容协议支持自动获取模型目录，"
    "请手动添加模型。"
)

# httpx per-operation timeouts are not a total deadline; body reads also check wall clock.
_monotonic = time.monotonic


class UnsupportedModelsFileError(RuntimeError):
    """models.json uses an unsupported schema and is left byte-for-byte untouched."""


class CredentialsError(RuntimeError):
    """The credential file outside the repository could not be written."""


class ProviderDiscoveryError(RuntimeError):
    """The provider's model catalog could not be fetched."""


def require_implemented_protocol(protocol: str) -> None:
    if protocol not in SUPPORTED_PROTOCOLS:
        raise ValueError(
            f"不支持的协议：{protocol!r}；可选：{', '.join(SUPPORTED_PROTOCOLS)}"
        )
    if protocol not in IMPLEMENTED_PROTOCOLS:
        raise ValueError(
            f"协议尚未实现：{protocol!r}；当前可用：{', '.join(IMPLEMENTED_PROTOCOLS)}"
        )


def _optional_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_bool(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def _optional_str(value: Any) -> Optional[str]:
    text = str(value).strip() if value is not None else ""
    return text or None


_UNSET: Any = object()


def _pick(value: Any, fallback: Any) -> Any:
    return fallback if value is _UNSET else value


@dataclass
class Provider:
    """One API host shared by model entries.

    Sampling fields are provider defaults; None means the client default applies.
    """

    id: str
    name: str
    protocol: str = PROTOCOL_OPENAI
    base_url: str = ""
    api_key_env: str = "LLM_API_KEY"
    preset: bool = False
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    thinking: Optional[bool] = None
    reasoning_effort: Optional[str] = None


@dataclass
class ModelEntry:
    id: str
    provider_id: str
    model: str
    name: str
    source: str = "manual"
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    thinking: Optional[bool] = None
    reasoning_effort: Optional[str] = None
    context_window: Optional[int] = None


@dataclass(frozen=True)
class ResolvedModel:
    """Runtime model view with provider defaults already inherited.

    None sampling values mean the client default; context_window is entry-only.
    """

    id: str
    provider_id: str
    name: str
    model: str
    protocol: str
    base_url: str
    api_key_env: str
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    thinking: Optional[bool] = None
    reasoning_effort: Optional[str] = None
    context_window: Optional[int] = None


class ModelStore:
    def __init__(self, settings: Settings, *, home_dir: Optional[Path] = None) -> None:
        self.settings = settings
        self.data_file = settings.data_path / "models.json"
        self.credentials_file = (home_dir or Path.home()) / ".qianfan" / "credentials.json"
        self.providers: Dict[str, Provider] = {}
        self.model_entries: Dict[str, ModelEntry] = {}
        self.default_id = DEFAULT_MODEL_ID
        self._load()

    def _seed(self) -> None:
        base_url = self.settings.llm_base_url or _DEEPSEEK_FALLBACK
        if not self.settings.llm_base_url and (self.settings.llm_provider or "").lower() not in (
            "",
            "deepseek",
        ):
            logger.warning(
                "llm_provider %r has no preset; seeding the DeepSeek endpoint",
                self.settings.llm_provider,
            )
        preset = not self.settings.llm_base_url and (
            self.settings.llm_provider or "deepseek"
        ).lower() == "deepseek"
        provider = Provider(
            id=DEFAULT_MODEL_ID,
            name="默认配置",
            protocol=PROTOCOL_OPENAI,
            base_url=base_url,
            api_key_env="LLM_API_KEY",
            preset=preset,
        )
        entry = ModelEntry(
            id=DEFAULT_MODEL_ID,
            provider_id=DEFAULT_MODEL_ID,
            model=self.settings.llm_model,
            name="默认配置",
            source="manual",
        )
        self.providers = {provider.id: provider}
        self.model_entries = {entry.id: entry}
        self.default_id = entry.id
        self._save()

    @staticmethod
    def _quarantine(path: Path) -> None:
        backup = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
        try:
            os.replace(path, backup)
            logger.warning("unreadable %s moved to %s", path.name, backup.name)
        except OSError:
            pass

    def _load(self) -> None:
        try:
            text = self.data_file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            self._quarantine(self.data_file)
            self._seed()
            return
        except OSError:
            self._seed()
            return
        try:
            raw = json.loads(text)
        except ValueError:
            self._quarantine(self.data_file)
            self._seed()
            return
        if not isinstance(raw, dict):
            self._quarantine(self.data_file)
            self._seed()
            return
        try:
            version = int(raw.get("schema_version") or 0)
        except (TypeError, ValueError):
            version = 0
        if version == SCHEMA_VERSION:
            self._load_v2(raw)
        elif version < SCHEMA_VERSION:
            raise UnsupportedModelsFileError(
                f"{self.data_file} 是旧版 models.json（schema_version={version}）；"
                f"本版本只接受 schema_version {SCHEMA_VERSION}"
                "（Provider + 模型目录）。文件保持原样未改动："
                "请先备份并删除该文件后，在设置页重新添加 Provider 与模型。"
            )
        else:
            logger.warning(
                "models.json schema_version %d is newer than this build (%d); "
                "moving it aside and seeding the default provider",
                version,
                SCHEMA_VERSION,
            )
            self._quarantine(self.data_file)
            self._seed()

    def _load_v2(self, raw: Dict[str, Any]) -> None:
        providers: Dict[str, Provider] = {}
        for item in raw.get("providers") or []:
            if not isinstance(item, dict):
                continue
            try:
                provider = Provider(
                    id=str(item["id"]),
                    name=str(item.get("name") or item["id"]),
                    protocol=str(item.get("protocol") or PROTOCOL_OPENAI),
                    base_url=str(item.get("base_url") or ""),
                    api_key_env=str(item.get("api_key_env") or "LLM_API_KEY"),
                    preset=bool(item.get("preset")),
                    temperature=_optional_float(item.get("temperature")),
                    max_tokens=_optional_int(item.get("max_tokens")),
                    thinking=_optional_bool(item.get("thinking")),
                    reasoning_effort=_optional_str(item.get("reasoning_effort")),
                )
            except (KeyError, TypeError):
                continue
            if not (provider.id and provider.base_url):
                continue
            if provider.protocol not in SUPPORTED_PROTOCOLS:
                logger.warning(
                    "dropping provider %r: unknown protocol %r",
                    provider.id,
                    provider.protocol,
                )
                continue
            providers[provider.id] = provider
        entries: Dict[str, ModelEntry] = {}
        for item in raw.get("models") or []:
            if not isinstance(item, dict):
                continue
            try:
                entry = ModelEntry(
                    id=str(item["id"]),
                    provider_id=str(item["provider_id"]),
                    model=str(item.get("model") or ""),
                    name=str(item.get("name") or item["id"]),
                    source=str(item.get("source") or "manual"),
                    temperature=_optional_float(item.get("temperature")),
                    max_tokens=_optional_int(item.get("max_tokens")),
                    thinking=_optional_bool(item.get("thinking")),
                    reasoning_effort=_optional_str(item.get("reasoning_effort")),
                    context_window=_optional_int(item.get("context_window")),
                )
            except (KeyError, TypeError):
                continue
            if entry.id and entry.provider_id in providers and entry.model:
                entries[entry.id] = entry
        if not entries:
            self._quarantine(self.data_file)
            self._seed()
            return
        self.providers = providers
        self.model_entries = entries
        default = str(raw.get("default") or "")
        self.default_id = default if default in entries else next(iter(entries))

    def _save(self) -> None:
        self.data_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "default": self.default_id,
            "providers": [asdict(provider) for provider in self.providers.values()],
            "models": [asdict(entry) for entry in self.model_entries.values()],
        }
        tmp = self.data_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.data_file)

    def get_model(self, model_id: str) -> Optional[ModelEntry]:
        return self.model_entries.get(model_id)

    @staticmethod
    def _effective_params(provider: Provider, entry: ModelEntry) -> Dict[str, Any]:
        return {
            "temperature": (
                entry.temperature
                if entry.temperature is not None
                else provider.temperature
            ),
            "max_tokens": (
                entry.max_tokens if entry.max_tokens is not None else provider.max_tokens
            ),
            "thinking": (
                entry.thinking if entry.thinking is not None else provider.thinking
            ),
            "reasoning_effort": (
                entry.reasoning_effort
                if entry.reasoning_effort is not None
                else provider.reasoning_effort
            ),
        }

    def resolve(self, model_id: Optional[str]) -> Optional[ResolvedModel]:
        """Resolve an explicit model id, or the default only when the id is empty.

        Unknown ids return None rather than silently routing to another provider.
        """
        entry = self.model_entries.get(model_id or self.default_id)
        if entry is None:
            return None
        provider = self.providers.get(entry.provider_id)
        if provider is None:
            return None
        return ResolvedModel(
            id=entry.id,
            provider_id=provider.id,
            name=entry.name,
            model=entry.model,
            protocol=provider.protocol,
            base_url=provider.base_url,
            api_key_env=provider.api_key_env,
            context_window=entry.context_window,
            **self._effective_params(provider, entry),
        )

    def model_public(self, model_id: str) -> Dict[str, Any]:
        entry = self.model_entries.get(model_id)
        if entry is None:
            raise KeyError(model_id)
        return asdict(entry)

    @staticmethod
    def _validate_context_window(context_window: Optional[int]) -> None:
        if context_window is None:
            return
        if (
            isinstance(context_window, bool)
            or not isinstance(context_window, int)
            or context_window < 1
        ):
            raise ValueError("context_window must be a positive integer")

    @staticmethod
    def _validate_provider_fields(
        *,
        base_url: str,
        api_key_env: str,
        protocol: str,
        provider_id: Optional[str] = None,
    ) -> None:
        if provider_id is not None and not PROVIDER_ID_RE.fullmatch(provider_id):
            raise ValueError(
                f"invalid provider id {provider_id!r}: must match ^[a-z][a-z0-9_-]*$"
            )
        if not base_url:
            raise ValueError("base_url is required")
        if urlparse(base_url).scheme not in ("http", "https"):
            raise ValueError("base_url must be an http(s) URL")
        if not _ENV_NAME_RE.fullmatch(api_key_env):
            raise ValueError("api_key_env must be an environment variable name")
        if protocol not in SUPPORTED_PROTOCOLS:
            raise ValueError(
                f"unsupported protocol {protocol!r} (choose from "
                f"{', '.join(SUPPORTED_PROTOCOLS)})"
            )

    @staticmethod
    def _validate_model_params(
        *,
        protocol: str,
        temperature: Optional[float],
        max_tokens: Optional[int],
        thinking: Optional[bool],
        reasoning_effort: Optional[str],
    ) -> None:
        limit = 1.0 if protocol == PROTOCOL_ANTHROPIC else 2.0
        if temperature is not None and not 0.0 <= float(temperature) <= limit:
            raise ValueError(
                f"temperature must be between 0 and {limit:g} "
                f"for protocol {protocol!r}"
            )
        if max_tokens is not None and int(max_tokens) < 1:
            raise ValueError("max_tokens must be a positive integer")
        if thinking is not None and not isinstance(thinking, bool):
            raise ValueError("thinking must be a boolean")
        if reasoning_effort is not None and reasoning_effort not in (
            "low",
            "medium",
            "high",
        ):
            raise ValueError("reasoning_effort must be one of low / medium / high")

    @staticmethod
    def _validate_protocol_params(
        *,
        protocol: str,
        thinking: Optional[bool],
        reasoning_effort: Optional[str],
    ) -> None:
        """Reject Anthropic thinking settings that current history cannot carry.

        Extended thinking requires replaying the signed assistant thinking block, which
        OpenAI-style message history cannot preserve.
        """
        if protocol != PROTOCOL_ANTHROPIC:
            return
        if thinking:
            raise ValueError(
                "Anthropic 适配器暂不支持 thinking（需要保留 thinking 签名）；"
                "请先关闭或清空 thinking 再使用 anthropic 协议"
            )
        if reasoning_effort is not None:
            raise ValueError(
                "Anthropic 适配器暂不支持 reasoning_effort；"
                "请先清空 reasoning_effort 再使用 anthropic 协议"
            )

    def _validate_provider_entries_runnable(self, provider: Provider) -> None:
        for entry in self.model_entries.values():
            if entry.provider_id != provider.id:
                continue
            params = self._effective_params(provider, entry)
            self._validate_model_params(protocol=provider.protocol, **params)
            self._validate_protocol_params(
                protocol=provider.protocol,
                thinking=params["thinking"],
                reasoning_effort=params["reasoning_effort"],
            )

    @staticmethod
    def _require_model_name(model: Any) -> str:
        cleaned = str(model or "").strip()
        if not cleaned:
            raise ValueError("model is required")
        return cleaned

    def _new_entry_id(self, reserved: Optional[set[str]] = None) -> str:
        candidate = uuid.uuid4().hex[:12]
        while candidate in self.model_entries or (
            reserved is not None and candidate in reserved
        ):
            candidate = uuid.uuid4().hex[:12]
        return candidate

    def _build_entry(
        self,
        provider: Provider,
        *,
        model: str,
        name: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        thinking: Optional[bool] = None,
        reasoning_effort: Optional[str] = None,
        context_window: Optional[int] = None,
        reserved: Optional[set[str]] = None,
    ) -> ModelEntry:
        self._validate_model_params(
            protocol=provider.protocol,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
        )
        self._validate_protocol_params(
            protocol=provider.protocol,
            thinking=thinking if thinking is not None else provider.thinking,
            reasoning_effort=(
                reasoning_effort
                if reasoning_effort is not None
                else provider.reasoning_effort
            ),
        )
        self._validate_context_window(context_window)
        return ModelEntry(
            id=self._new_entry_id(reserved),
            provider_id=provider.id,
            model=model,
            name=(name or "").strip() or model,
            source="manual",
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            context_window=context_window,
        )

    def set_default(self, model_id: str) -> None:
        if model_id not in self.model_entries:
            raise KeyError(model_id)
        self.default_id = model_id
        self._save()

    def get_provider(self, provider_id: str) -> Optional[Provider]:
        return self.providers.get(provider_id)

    def _provider_public(
        self, provider: Provider, pasted: Optional[Dict[str, str]] = None
    ) -> Dict[str, Any]:
        key, source = self._provider_key_state(provider.id, pasted=pasted)
        data = asdict(provider)
        data["key_set"] = bool(key)
        data["key_source"] = source
        return data

    def provider_public(self, provider_id: str) -> Dict[str, Any]:
        provider = self.providers.get(provider_id)
        if provider is None:
            raise KeyError(provider_id)
        return self._provider_public(provider)

    def list_providers(self) -> List[Dict[str, Any]]:
        pasted = self._credentials()
        return [
            self._provider_public(provider, pasted=pasted)
            for provider in self.providers.values()
        ]

    def add_provider(
        self,
        *,
        id: str,
        name: str,
        base_url: str,
        protocol: str = PROTOCOL_OPENAI,
        api_key_env: str = "LLM_API_KEY",
        key: str = "",
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        thinking: Optional[bool] = None,
        reasoning_effort: Optional[str] = None,
        models: Optional[List[Dict[str, Any]]] = None,
    ) -> Provider:
        provider_id = id.strip()
        if provider_id in self.providers:
            raise ValueError(f"provider {provider_id!r} already exists")
        protocol = protocol.strip() or PROTOCOL_OPENAI
        base_url = base_url.strip()
        api_key_env = (api_key_env or "LLM_API_KEY").strip()
        self._validate_provider_fields(
            base_url=base_url,
            api_key_env=api_key_env,
            protocol=protocol,
            provider_id=provider_id,
        )
        self._validate_model_params(
            protocol=protocol,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
        )
        self._validate_protocol_params(
            protocol=protocol,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
        )
        provider = Provider(
            id=provider_id,
            name=(name.strip() or provider_id),
            protocol=protocol,
            base_url=base_url,
            api_key_env=api_key_env,
            preset=False,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
        )
        entries = self._prepare_new_entries(provider, models or [])
        self.providers[provider.id] = provider
        for entry in entries:
            self.model_entries[entry.id] = entry
        try:
            self._save()
        except Exception:
            self._rollback_provider_create(provider.id, entries, persist=False)
            raise
        if key.strip():
            try:
                self.set_provider_key(provider.id, key)
            except CredentialsError:
                self._rollback_provider_create(provider.id, entries)
                raise
        return provider

    def _prepare_new_entries(
        self, provider: Provider, drafts: List[Dict[str, Any]]
    ) -> List[ModelEntry]:
        entries: List[ModelEntry] = []
        seen_models: set[str] = set()
        reserved_ids: set[str] = set()
        for draft in drafts:
            if not isinstance(draft, dict):
                raise ValueError("model entries must be objects")
            model = self._require_model_name(draft.get("model"))
            if model in seen_models:
                raise ValueError(
                    f"model {model!r} already exists for provider {provider.id!r}"
                )
            seen_models.add(model)
            entry = self._build_entry(
                provider,
                model=model,
                name=draft.get("name"),
                temperature=draft.get("temperature"),
                max_tokens=draft.get("max_tokens"),
                thinking=draft.get("thinking"),
                reasoning_effort=draft.get("reasoning_effort"),
                context_window=draft.get("context_window"),
                reserved=reserved_ids,
            )
            reserved_ids.add(entry.id)
            entries.append(entry)
        return entries

    def _rollback_provider_create(
        self,
        provider_id: str,
        entries: List[ModelEntry],
        *,
        persist: bool = True,
    ) -> None:
        self.providers.pop(provider_id, None)
        for entry in entries:
            self.model_entries.pop(entry.id, None)
        if not persist:
            return
        try:
            self._save()
        except OSError as exc:
            logger.warning(
                "rollback after a failed key write could not persist %s: %s",
                self.data_file,
                exc,
            )

    def update_provider(
        self,
        provider_id: str,
        *,
        name: Optional[str] = None,
        base_url: Optional[str] = None,
        protocol: Optional[str] = None,
        api_key_env: Optional[str] = None,
        key: Optional[str] = None,
        temperature: Any = _UNSET,
        max_tokens: Any = _UNSET,
        thinking: Any = _UNSET,
        reasoning_effort: Any = _UNSET,
    ) -> Provider:
        provider = self.providers.get(provider_id)
        if provider is None:
            raise KeyError(provider_id)
        candidate = replace(
            provider,
            name=provider.name if name is None else (name.strip() or provider.name),
            base_url=provider.base_url if base_url is None else base_url.strip(),
            protocol=provider.protocol if protocol is None else protocol.strip(),
            api_key_env=(
                provider.api_key_env if api_key_env is None else api_key_env.strip()
            ),
            preset=(
                provider.preset
                if base_url is None or base_url.strip() == provider.base_url
                else False
            ),
            temperature=_pick(temperature, provider.temperature),
            max_tokens=_pick(max_tokens, provider.max_tokens),
            thinking=_pick(thinking, provider.thinking),
            reasoning_effort=_pick(reasoning_effort, provider.reasoning_effort),
        )
        self._validate_provider_fields(
            base_url=candidate.base_url,
            api_key_env=candidate.api_key_env,
            protocol=candidate.protocol,
        )
        self._validate_model_params(
            protocol=candidate.protocol,
            temperature=candidate.temperature,
            max_tokens=candidate.max_tokens,
            thinking=candidate.thinking,
            reasoning_effort=candidate.reasoning_effort,
        )
        self._validate_protocol_params(
            protocol=candidate.protocol,
            thinking=candidate.thinking,
            reasoning_effort=candidate.reasoning_effort,
        )
        self._validate_provider_entries_runnable(candidate)
        if key is not None:
            self.set_provider_key(provider_id, key)
        self.providers[provider_id] = candidate
        self._save()
        return candidate

    def delete_provider(self, provider_id: str) -> None:
        provider = self.providers.get(provider_id)
        if provider is None:
            raise KeyError(provider_id)
        entries = [
            entry
            for entry in self.model_entries.values()
            if entry.provider_id == provider_id
        ]
        if len(self.model_entries) - len(entries) < 1:
            raise ValueError("cannot delete the last model profile")
        self._revoke_provider_key(provider.id)
        for entry in entries:
            del self.model_entries[entry.id]
        del self.providers[provider.id]
        if self.default_id not in self.model_entries:
            self.default_id = next(iter(self.model_entries))
        self._save()

    def list_models(self, provider_id: str) -> List[Dict[str, Any]]:
        if provider_id not in self.providers:
            raise KeyError(provider_id)
        return [
            asdict(entry)
            for entry in self.model_entries.values()
            if entry.provider_id == provider_id
        ]

    def add_model(
        self,
        provider_id: str,
        *,
        model: str,
        name: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        thinking: Optional[bool] = None,
        reasoning_effort: Optional[str] = None,
        context_window: Optional[int] = None,
    ) -> ModelEntry:
        if provider_id not in self.providers:
            raise KeyError(provider_id)
        provider = self.providers[provider_id]
        model = self._require_model_name(model)
        if any(
            entry.provider_id == provider_id and entry.model == model
            for entry in self.model_entries.values()
        ):
            raise ValueError(f"model {model!r} already exists for provider {provider_id!r}")
        entry = self._build_entry(
            provider,
            model=model,
            name=name,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            context_window=context_window,
        )
        self.model_entries[entry.id] = entry
        self._save()
        return entry

    def update_model(
        self,
        provider_id: str,
        model_id: str,
        *,
        model: Optional[str] = None,
        name: Optional[str] = None,
        temperature: Any = _UNSET,
        max_tokens: Any = _UNSET,
        thinking: Any = _UNSET,
        reasoning_effort: Any = _UNSET,
        context_window: Any = _UNSET,
    ) -> ModelEntry:
        """Edit a catalog entry; omitted sampling fields are unchanged and explicit None clears them.

        Cleared entry overrides fall back to provider or client defaults; context_window
        is entry-only and explicit None means unknown.
        """
        if provider_id not in self.providers:
            raise KeyError(provider_id)
        provider = self.providers[provider_id]
        entry = self.model_entries.get(model_id)
        if entry is None or entry.provider_id != provider_id:
            raise KeyError(model_id)
        candidate_model = self._require_model_name(
            entry.model if model is None else model
        )
        if any(
            other.id != entry.id
            and other.provider_id == provider_id
            and other.model == candidate_model
            for other in self.model_entries.values()
        ):
            raise ValueError(
                f"model {candidate_model!r} already exists for provider {provider_id!r}"
            )
        candidate = replace(
            entry,
            model=candidate_model,
            name=entry.name if name is None else ((name or "").strip() or entry.name),
            temperature=_pick(temperature, entry.temperature),
            max_tokens=_pick(max_tokens, entry.max_tokens),
            thinking=_pick(thinking, entry.thinking),
            reasoning_effort=_pick(reasoning_effort, entry.reasoning_effort),
            context_window=_pick(context_window, entry.context_window),
        )
        self._validate_model_params(
            protocol=provider.protocol,
            temperature=candidate.temperature,
            max_tokens=candidate.max_tokens,
            thinking=candidate.thinking,
            reasoning_effort=candidate.reasoning_effort,
        )
        self._validate_protocol_params(
            protocol=provider.protocol,
            thinking=(
                candidate.thinking
                if candidate.thinking is not None
                else provider.thinking
            ),
            reasoning_effort=(
                candidate.reasoning_effort
                if candidate.reasoning_effort is not None
                else provider.reasoning_effort
            ),
        )
        self._validate_context_window(candidate.context_window)
        self.model_entries[entry.id] = candidate
        self._save()
        return candidate

    def delete_model(self, provider_id: str, model_id: str) -> None:
        """Delete a catalog entry while keeping default pointed at a live entry.

        The final catalog entry cannot be deleted.
        """
        if provider_id not in self.providers:
            raise KeyError(provider_id)
        entry = self.model_entries.get(model_id)
        if entry is None or entry.provider_id != provider_id:
            raise KeyError(model_id)
        if len(self.model_entries) == 1:
            raise ValueError("cannot delete the last model profile")
        del self.model_entries[model_id]
        if self.default_id == model_id:
            self.default_id = next(iter(self.model_entries))
        self._save()

    def ensure_model_entry(self, provider_id: str, model: str) -> ModelEntry:
        if provider_id not in self.providers:
            raise KeyError(provider_id)
        model = self._require_model_name(model)
        for entry in self.model_entries.values():
            if entry.provider_id == provider_id and entry.model == model:
                return entry
        return self.add_model(provider_id, model=model)

    def discover_models(
        self, provider_id: str, *, transport: Any = None
    ) -> List[Dict[str, Any]]:
        provider = self.providers.get(provider_id)
        if provider is None:
            raise KeyError(provider_id)
        existing = {
            entry.model
            for entry in self.model_entries.values()
            if entry.provider_id == provider_id
        }
        candidates = discover_provider_models(
            provider, self.provider_key_for(provider_id), transport=transport
        )
        return [
            {**candidate, "added": candidate["model"] in existing}
            for candidate in candidates
        ]

    def _credentials(self) -> Dict[str, str]:
        try:
            text = self.credentials_file.read_text(encoding="utf-8")
        except OSError:
            return {}
        try:
            raw = json.loads(text)
        except ValueError:
            self._quarantine(self.credentials_file)
            return {}
        return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}

    def _save_credentials(self, data: Dict[str, str]) -> None:
        tmp = self.credentials_file.with_suffix(".json.tmp")
        try:
            self.credentials_file.parent.mkdir(parents=True, exist_ok=True)
            # POSIX applies 0600 at creation; Windows relies on the user-profile ACL.
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.replace(tmp, self.credentials_file)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            logger.warning(
                "credentials write failed for %s: %s",
                self.credentials_file,
                exc,
                exc_info=True,
            )
            raise CredentialsError(
                f"cannot write credentials file {self.credentials_file}: "
                f"{exc.strerror or exc}. Grant this process write access to the "
                "user profile directory, start qianfan outside a restricted "
                "sandbox, or set the environment variable this profile uses "
                "instead of pasting the key."
            ) from exc

    def _revoke_provider_key(self, provider_id: str) -> None:
        credentials = self._credentials()
        if credentials.pop(provider_id, None) is not None:
            self._save_credentials(credentials)

    def set_provider_key(self, provider_id: str, key: str) -> None:
        if provider_id not in self.providers:
            raise KeyError(provider_id)
        data = self._credentials()
        if key.strip():
            data[provider_id] = key.strip()
        else:
            data.pop(provider_id, None)
        self._save_credentials(data)

    def provider_key_for(self, provider_id: str) -> str:
        provider = self.providers.get(provider_id)
        if provider is None:
            raise KeyError(provider_id)
        return self._provider_key_state(provider_id)[0]

    def _provider_key_state(
        self, provider_id: str, *, pasted: Optional[Dict[str, str]] = None
    ) -> tuple[str, str]:
        provider = self.providers.get(provider_id)
        if provider is None:
            return "", "none"
        pasted = self._credentials() if pasted is None else pasted
        if pasted.get(provider_id):
            return pasted[provider_id], "pasted"
        env_key = os.environ.get(provider.api_key_env, "")
        return env_key, ("env" if env_key else "none")

    def key_for(self, model_id: str) -> str:
        entry = self.model_entries.get(model_id)
        if entry is None:
            return ""
        return self._provider_key_state(entry.provider_id)[0]

    def secret_values(self) -> set[str]:
        values = {v for v in self._credentials().values() if v}
        for provider in self.providers.values():
            env_key = os.environ.get(provider.api_key_env, "")
            if env_key:
                values.add(env_key)
        return values


def resolve_discovery_key(api_key_env: str, key: str) -> str:
    form_key = (key or "").strip()
    if form_key:
        return form_key
    return os.environ.get((api_key_env or "LLM_API_KEY").strip(), "")


def discover_draft_models(
    *,
    protocol: str,
    base_url: str,
    api_key_env: str = "LLM_API_KEY",
    key: str = "",
    transport: Any = None,
) -> List[Dict[str, str]]:
    """Validate and probe an unsaved provider without persisting it.

    Upstream errors are redacted before leaving this function.
    """
    protocol = (protocol or PROTOCOL_OPENAI).strip() or PROTOCOL_OPENAI
    base_url = (base_url or "").strip()
    api_key_env = (api_key_env or "LLM_API_KEY").strip()
    ModelStore._validate_provider_fields(
        base_url=base_url,
        api_key_env=api_key_env,
        protocol=protocol,
    )
    # Model discovery currently supports only OpenAI-compatible providers.
    if protocol != PROTOCOL_OPENAI:
        raise ProviderDiscoveryError(_DISCOVERY_UNSUPPORTED_PROTOCOL)
    provider = Provider(
        id="draft",
        name="draft",
        protocol=protocol,
        base_url=base_url,
        api_key_env=api_key_env,
    )
    resolved_key = resolve_discovery_key(api_key_env, key)
    try:
        return discover_provider_models(provider, resolved_key, transport=transport)
    except ProviderDiscoveryError as exc:
        message = str(exc)
        if resolved_key:
            message = message.replace(resolved_key, "[redacted]")
        if message == str(exc):
            raise
        raise ProviderDiscoveryError(message) from exc


def discover_provider_models(
    provider: Provider, key: str, *, transport: Any = None
) -> List[Dict[str, str]]:
    """Fetch GET <base_url>/models without persistence or following redirects.

    Time and response size are bounded; error text never interpolates the key.
    Discovery is not a conversation and sends no session header.
    """
    if provider.protocol != PROTOCOL_OPENAI:
        raise ProviderDiscoveryError(_DISCOVERY_UNSUPPORTED_PROTOCOL)
    import httpx

    url = f"{provider.base_url.rstrip('/')}/models"
    # Discovery is not a conversation, so no session header is sent.
    headers = {"User-Agent": QIANFAN_USER_AGENT}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    timeout_message = f"请求超时（{DISCOVER_TIMEOUT_SEC:.0f}s）：检查 API 地址是否可达。"
    # Body-phase wall clock supplements httpx's connect/header per-operation timeouts.
    deadline = _monotonic() + DISCOVER_TIMEOUT_SEC
    try:
        with httpx.Client(
            timeout=DISCOVER_TIMEOUT_SEC,
            follow_redirects=False,
            transport=transport,
        ) as client:
            # A slow-drip body must not keep the request thread alive indefinitely.
            if _monotonic() > deadline:
                raise ProviderDiscoveryError(timeout_message)
            with client.stream("GET", url, headers=headers) as response:
                status = response.status_code
                if 300 <= status < 400:
                    raise ProviderDiscoveryError(
                        f"API 地址返回重定向（HTTP {status}），请直接填写最终地址。"
                    )
                if status in (401, 403):
                    raise ProviderDiscoveryError(
                        f"认证失败（HTTP {status}）：检查该 Provider 的 Key 是否有效。"
                    )
                if status >= 400:
                    raise ProviderDiscoveryError(f"获取模型目录失败（HTTP {status}）。")
                chunks: List[bytes] = []
                size = 0
                for chunk in response.iter_bytes():
                    if _monotonic() > deadline:
                        raise ProviderDiscoveryError(timeout_message)
                    size += len(chunk)
                    if size > DISCOVER_MAX_BYTES:
                        raise ProviderDiscoveryError(
                            "模型目录响应超过大小上限（1 MB），已放弃读取。"
                        )
                    chunks.append(chunk)
                if _monotonic() > deadline:
                    raise ProviderDiscoveryError(timeout_message)
                body = b"".join(chunks)
    except ProviderDiscoveryError:
        raise
    except httpx.TimeoutException as exc:
        raise ProviderDiscoveryError(timeout_message) from exc
    except httpx.HTTPError as exc:
        raise ProviderDiscoveryError(
            f"无法连接 API 地址：{type(exc).__name__}"
        ) from exc
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise ProviderDiscoveryError("模型目录返回的不是合法 JSON。") from exc
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ProviderDiscoveryError("模型目录响应格式不符：缺少 data 数组。")
    candidates: List[Dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        candidates.append(
            {
                "model": model_id,
                "name": str(item.get("name") or model_id).strip() or model_id,
            }
        )
    return candidates
