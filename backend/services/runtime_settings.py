"""#364b/#362b/#394: global runtime settings persisted in ``data/runtime.json``.

The current schema is v3::

    {"schema_version": 3, "max_steps": 15,
     "context_token_budget_override": 64000,
     "context_compress_strategy": "truncate"}

``context_token_budget_override`` is the **file-layer** override only; it may
be omitted or ``null`` (= no file override). ``max_steps`` and
``context_compress_strategy`` stay required. Older files (v1 with only
``max_steps``; v2 with ``max_steps`` + optional budget override) are still
accepted and load with no stored strategy; reading them never rewrites them.
The first explicit save writes v3 and preserves every field. Older builds keep
their existing strict version check, so they reject the newer schema instead
of silently stripping new fields.

Effective values resolve without writing: for ``max_steps`` and
``context_compress_strategy`` file > env > default; for the context budget
file override > env (``context_token_budget`` explicitly set) > model
(``floor(context_window * 0.8)``, #362c) > default.
The store is read once at construction. The settings API updates the cache and
the file atomically, so the next round sees the new value without a restart;
agent runtimes already built keep the values they were built with.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from ..config import Settings

SCHEMA_VERSION = 3
RUNTIME_FILE_NAME = "runtime.json"
#: Semantic floor: max_steps counts LLM calls per round. There is no documented
#: upper bound; the existing env value is intentionally unconstrained, so this
#: new write face must not invent one.
MIN_MAX_STEPS = 1
#: The context budget is also an estimate count; it must be strictly positive.
MIN_CONTEXT_TOKEN_BUDGET = 1
#: #394: the context compression strategy. Default stays ``truncate`` (zero
#: extra LLM calls); switching the default is a separate decision.
COMPRESS_STRATEGIES = ("truncate", "summarize")
DEFAULT_COMPRESS_STRATEGY = "truncate"


def derive_context_budget(
    window: int | None,
    override: int | None,
    env_value: int | None,
    default: int,
) -> tuple[int, str]:
    """Resolve the effective budget and its source (#362c).

    Precedence is ``file`` override > explicit env value > model window >
    default. A known window derives ``max(1, floor(window * 0.8))`` in the
    calibrated estimator's units. Non-positive windows are treated as unknown
    (the model store rejects them before they reach here).
    """
    if override is not None:
        return override, "file"
    if env_value is not None:
        return env_value, "env"
    if window is not None and window > 0:
        return max(1, window * 4 // 5), "model"
    return default, "default"


class RuntimeSettingsError(ValueError):
    """Unreadable / invalid ``data/runtime.json`` or an invalid save value."""


class RuntimeSettingsWriteError(Exception):
    """Persisting ``data/runtime.json`` failed (IO, not validation)."""


@dataclass(frozen=True)
class RuntimeSettingsSnapshot:
    """The effective settings plus where each value came from."""

    max_steps: int
    source: str  # file | env | default
    exists: bool
    context_token_budget_override: int | None
    context_token_budget: int
    context_token_budget_source: str  # file | env | model | default
    #: The model window used for this snapshot (None = unknown / not consulted).
    context_window: int | None = None
    #: #394: effective compression strategy and where it came from.
    context_compress_strategy: str = DEFAULT_COMPRESS_STRATEGY
    context_compress_strategy_source: str = "default"  # file | env | default


class RuntimeSettingsStore:
    """One process's runtime settings, with a cached effective snapshot."""

    def __init__(
        self,
        settings: Settings,
        *,
        model_window_provider: Callable[[], int | None] | None = None,
    ) -> None:
        self.settings = settings
        self.path: Path = settings.data_path / RUNTIME_FILE_NAME
        self._model_window_provider = model_window_provider
        self._lock = threading.Lock()
        self._snapshot = self._load()

    @property
    def max_steps(self) -> int:
        return self._snapshot.max_steps

    @property
    def source(self) -> str:
        return self._snapshot.source

    def snapshot(self) -> RuntimeSettingsSnapshot:
        """The current effective snapshot for the default/current model.

        Recomputed on read so a live default-model window edit is visible to
        GET without a restart; rounds still freeze their own values through
        :meth:`snapshot_for_window`.
        """
        return self.snapshot_for_window(self._current_window())

    def snapshot_for_window(self, window: int | None) -> RuntimeSettingsSnapshot:
        """The effective snapshot using ``window`` as the model input."""
        current = self._snapshot
        budget, source = self._effective_budget(
            current.context_token_budget_override, window
        )
        return replace(
            current,
            context_token_budget=budget,
            context_token_budget_source=source,
            context_window=window,
        )

    def save(
        self,
        max_steps: int | None = None,
        *,
        context_token_budget_override: int | None = None,
        override_provided: bool = False,
        context_compress_strategy: str | None = None,
        strategy_provided: bool = False,
    ) -> RuntimeSettingsSnapshot:
        """Partially update + atomically write v3; cache updates after replace.

        ``max_steps=None`` omits the field and keeps the value already in force
        (from the file when one exists, otherwise env / default);
        ``override_provided=False`` also keeps the stored override. When
        ``override_provided`` is true, an explicit ``None`` clears it.
        ``strategy_provided=False`` keeps the stored strategy; an explicit
        strategy must be ``truncate`` or ``summarize``. A save that sets only
        one field must preserve the others (#362b D8 / #394).
        """
        validated_max_steps = (
            None if max_steps is None else _validate_max_steps(max_steps)
        )
        validated_override = (
            _validate_budget_override(context_token_budget_override)
            if override_provided
            else None
        )
        validated_strategy: str | None = None
        if strategy_provided:
            validated_strategy = _validate_compress_strategy(
                context_compress_strategy
            )
        path = self.path
        with self._lock:
            current = self._snapshot
            stored_max_steps = (
                current.max_steps
                if validated_max_steps is None
                else validated_max_steps
            )
            stored_override = (
                validated_override
                if override_provided
                else current.context_token_budget_override
            )
            stored_strategy = (
                validated_strategy
                if validated_strategy is not None
                else current.context_compress_strategy
            )
            payload = {
                "schema_version": SCHEMA_VERSION,
                "max_steps": stored_max_steps,
                "context_token_budget_override": stored_override,
                "context_compress_strategy": stored_strategy,
            }
            text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
            tmp: Path | None = None
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = tempfile.mkstemp(
                    prefix=f"{path.name}.", suffix=".tmp", dir=str(path.parent)
                )
                tmp = Path(tmp_name)
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(text)
                # Windows AV / concurrent readers can hold the target briefly.
                # Same bounded-retry family as plugins_store.save_plugins_config
                # (5 attempts, 0.05s x attempt); kept local because the stores
                # own different validation/error contracts. Keep them in sync.
                for attempt in range(5):
                    try:
                        os.replace(tmp, path)
                        break
                    except PermissionError:
                        if attempt == 4:
                            raise
                        time.sleep(0.05 * (attempt + 1))
                window = self._current_window()
                budget, budget_source = self._effective_budget(
                    stored_override, window
                )
                self._snapshot = RuntimeSettingsSnapshot(
                    max_steps=stored_max_steps,
                    source="file",
                    exists=True,
                    context_token_budget_override=stored_override,
                    context_token_budget=budget,
                    context_token_budget_source=budget_source,
                    context_window=window,
                    context_compress_strategy=stored_strategy,
                    context_compress_strategy_source="file",
                )
            except OSError as exc:
                if tmp is not None:
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:  # pragma: no cover - best-effort cleanup
                        pass
                raise RuntimeSettingsWriteError(
                    f"保存失败：{exc}；旧文件未被修改（{path}）。"
                    "修法：确认 data/ 可写 / 磁盘空间后重试。"
                ) from None
        return self._snapshot

    def _load(self) -> RuntimeSettingsSnapshot:
        path = self.path
        if not path.exists():
            source = (
                "env" if "max_steps" in self.settings.model_fields_set else "default"
            )
            # Keep the existing env value untouched, including unusual values;
            # this store only constrains values written through its own API.
            window = self._current_window()
            budget, budget_source = self._effective_budget(None, window)
            strategy, strategy_source = self._effective_strategy(None)
            return RuntimeSettingsSnapshot(
                max_steps=int(self.settings.max_steps),
                source=source,
                exists=False,
                context_token_budget_override=None,
                context_token_budget=budget,
                context_token_budget_source=budget_source,
                context_window=window,
                context_compress_strategy=strategy,
                context_compress_strategy_source=strategy_source,
            )
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise self._error(f"不是 UTF-8 文本（{exc}）") from None
        except OSError as exc:
            raise self._error(f"无法读取（{exc}）") from None
        try:
            raw = json.loads(text)
        except ValueError as exc:
            raise self._error(f"JSON 解析失败（{exc}）") from None
        if not isinstance(raw, dict):
            raise self._error("顶层必须是 JSON 对象")
        version = raw.get("schema_version")
        supported = set(range(1, SCHEMA_VERSION + 1))
        if type(version) is not int or version not in supported:
            allowed = "、".join(str(v) for v in sorted(supported))
            raise self._error(
                f"schema_version 必须是 {allowed}（当前 {version!r}）"
            )
        try:
            value = _validate_max_steps(raw.get("max_steps"))
        except RuntimeSettingsError as exc:
            raise self._error(str(exc)) from None
        override: int | None = None
        if version >= 2:
            try:
                override = _validate_budget_override(
                    raw.get("context_token_budget_override")
                )
            except RuntimeSettingsError as exc:
                raise self._error(str(exc)) from None
        stored_strategy: str | None = None
        if version >= 3:
            try:
                stored_strategy = _validate_compress_strategy(
                    raw.get("context_compress_strategy")
                )
            except RuntimeSettingsError as exc:
                raise self._error(str(exc)) from None
        window = self._current_window()
        budget, budget_source = self._effective_budget(override, window)
        strategy, strategy_source = self._effective_strategy(stored_strategy)
        return RuntimeSettingsSnapshot(
            max_steps=value,
            source="file",
            exists=True,
            context_token_budget_override=override,
            context_token_budget=budget,
            context_token_budget_source=budget_source,
            context_window=window,
            context_compress_strategy=strategy,
            context_compress_strategy_source=strategy_source,
        )

    def _current_window(self) -> int | None:
        if self._model_window_provider is None:
            return None
        return self._model_window_provider()

    def _effective_budget(
        self, override: int | None, window: int | None
    ) -> tuple[int, str]:
        """Resolve file > env > model > default via the pure derivation."""
        default = int(self.settings.context_token_budget)
        env_value = (
            default
            if "context_token_budget" in self.settings.model_fields_set
            else None
        )
        return derive_context_budget(window, override, env_value, default)

    def _effective_strategy(self, stored: str | None) -> tuple[str, str]:
        """Resolve #394 strategy: file > env (explicit) > default truncate."""
        if stored is not None:
            return stored, "file"
        if "context_compress_strategy" in self.settings.model_fields_set:
            env_value = self.settings.context_compress_strategy
            # Keep the historical effective behaviour for unusual env values:
            # anything other than the exact "summarize" runs truncate anyway.
            if env_value in COMPRESS_STRATEGIES:
                return env_value, "env"
        return DEFAULT_COMPRESS_STRATEGY, "default"

    def _error(self, detail: str) -> RuntimeSettingsError:
        path = self.path
        version = SCHEMA_VERSION
        return RuntimeSettingsError(
            f"运行时设置 {path} 无效：{detail}。"
            f"修法：删除该文件回到 env/默认，或写成 "
            f'{{"schema_version": {version}, "max_steps": <正整数>, '
            f'"context_token_budget_override": <正整数或 null>, '
            f'"context_compress_strategy": "truncate" 或 "summarize"}}；'
            "本进程不会自动重置或改写该文件。"
        )


def _validate_max_steps(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeSettingsError("max_steps 必须是整数")
    if value < MIN_MAX_STEPS:
        raise RuntimeSettingsError(f"max_steps 必须 >= {MIN_MAX_STEPS}")
    return value


def _validate_budget_override(value: Any) -> int | None:
    """A v2+ override is ``null`` (clear) or a positive integer."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeSettingsError("context_token_budget_override 必须是整数或 null")
    if value < MIN_CONTEXT_TOKEN_BUDGET:
        raise RuntimeSettingsError(
            f"context_token_budget_override 必须 >= {MIN_CONTEXT_TOKEN_BUDGET}"
        )
    return value


def _validate_compress_strategy(value: Any) -> str:
    """A #394 strategy is exactly ``truncate`` or ``summarize``."""
    if not isinstance(value, str) or value not in COMPRESS_STRATEGIES:
        raise RuntimeSettingsError(
            "context_compress_strategy 必须是 truncate 或 summarize"
        )
    return value
