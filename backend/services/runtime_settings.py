"""#364b/#362b: global runtime settings persisted in ``data/runtime.json``.

The current schema is v2::

    {"schema_version": 2, "max_steps": 15,
     "context_token_budget_override": 64000}

``context_token_budget_override`` is the **file-layer** override only; it may
be omitted or ``null`` (= no file override). ``max_steps`` stays required.
A v1 file (``{"schema_version": 1, "max_steps": N}``) is still accepted and
loads with no override; reading it never rewrites it. The first explicit save
writes v2 and preserves both fields. A v1-only build keeps its existing strict
version check, so it rejects v2 instead of silently stripping the new field.

Effective values resolve without writing: for ``max_steps`` file > env >
default; for the context budget file override > env (``context_token_budget``
explicitly set) > default. The store is read once at construction. The settings
API updates the cache and the file atomically, so the next round sees the new
value without a restart; agent runtimes already built keep the values they were
built with.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Settings

SCHEMA_VERSION = 2
RUNTIME_FILE_NAME = "runtime.json"
#: Semantic floor: max_steps counts LLM calls per round. There is no documented
#: upper bound; the existing env value is intentionally unconstrained, so this
#: new write face must not invent one.
MIN_MAX_STEPS = 1
#: The context budget is also an estimate count; it must be strictly positive.
MIN_CONTEXT_TOKEN_BUDGET = 1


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
    context_token_budget_source: str  # file | env | default (model = 362c)


class RuntimeSettingsStore:
    """One process's runtime settings, with a cached effective snapshot."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.path: Path = settings.data_path / RUNTIME_FILE_NAME
        self._lock = threading.Lock()
        self._snapshot = self._load()

    @property
    def max_steps(self) -> int:
        return self._snapshot.max_steps

    @property
    def source(self) -> str:
        return self._snapshot.source

    def snapshot(self) -> RuntimeSettingsSnapshot:
        return self._snapshot

    def save(
        self,
        max_steps: int | None = None,
        *,
        context_token_budget_override: int | None = None,
        override_provided: bool = False,
    ) -> RuntimeSettingsSnapshot:
        """Partially update + atomically write v2; cache updates after replace.

        ``max_steps=None`` omits the field and keeps the value already in force
        (from the file when one exists, otherwise env / default);
        ``override_provided=False`` also keeps the stored override. When
        ``override_provided`` is true, an explicit ``None`` clears it. A save
        that sets only one field must preserve the other (#362b D8).
        """
        validated_max_steps = (
            None if max_steps is None else _validate_max_steps(max_steps)
        )
        validated_override = (
            _validate_budget_override(context_token_budget_override)
            if override_provided
            else None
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
            payload = {
                "schema_version": SCHEMA_VERSION,
                "max_steps": stored_max_steps,
                "context_token_budget_override": stored_override,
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
                budget, budget_source = self._effective_budget(stored_override)
                self._snapshot = RuntimeSettingsSnapshot(
                    max_steps=stored_max_steps,
                    source="file",
                    exists=True,
                    context_token_budget_override=stored_override,
                    context_token_budget=budget,
                    context_token_budget_source=budget_source,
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
            budget, budget_source = self._effective_budget(None)
            return RuntimeSettingsSnapshot(
                max_steps=int(self.settings.max_steps),
                source=source,
                exists=False,
                context_token_budget_override=None,
                context_token_budget=budget,
                context_token_budget_source=budget_source,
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
        supported = {1, SCHEMA_VERSION}
        if type(version) is not int or version not in supported:
            allowed = "1" if SCHEMA_VERSION == 1 else f"1 或 {SCHEMA_VERSION}"
            raise self._error(
                f"schema_version 必须是 {allowed}（当前 {version!r}）"
            )
        try:
            value = _validate_max_steps(raw.get("max_steps"))
        except RuntimeSettingsError as exc:
            raise self._error(str(exc)) from None
        override: int | None = None
        if version == 2:
            try:
                override = _validate_budget_override(
                    raw.get("context_token_budget_override")
                )
            except RuntimeSettingsError as exc:
                raise self._error(str(exc)) from None
        budget, budget_source = self._effective_budget(override)
        return RuntimeSettingsSnapshot(
            max_steps=value,
            source="file",
            exists=True,
            context_token_budget_override=override,
            context_token_budget=budget,
            context_token_budget_source=budget_source,
        )

    def _effective_budget(self, override: int | None) -> tuple[int, str]:
        """Resolve file > env > default; the model layer arrives in 362c."""
        if override is not None:
            return override, "file"
        if "context_token_budget" in self.settings.model_fields_set:
            return int(self.settings.context_token_budget), "env"
        return int(self.settings.context_token_budget), "default"

    def _error(self, detail: str) -> RuntimeSettingsError:
        path = self.path
        version = SCHEMA_VERSION
        return RuntimeSettingsError(
            f"运行时设置 {path} 无效：{detail}。"
            f"修法：删除该文件回到 env/默认，或写成 "
            f'{{"schema_version": {version}, "max_steps": <正整数>, '
            f'"context_token_budget_override": <正整数或 null>}}；'
            "本进程不会自动重置或改写该文件。"
        )


def _validate_max_steps(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeSettingsError("max_steps 必须是整数")
    if value < MIN_MAX_STEPS:
        raise RuntimeSettingsError(f"max_steps 必须 >= {MIN_MAX_STEPS}")
    return value


def _validate_budget_override(value: Any) -> int | None:
    """A v2 override is ``null`` (clear) or a positive integer."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeSettingsError("context_token_budget_override 必须是整数或 null")
    if value < MIN_CONTEXT_TOKEN_BUDGET:
        raise RuntimeSettingsError(
            f"context_token_budget_override 必须 >= {MIN_CONTEXT_TOKEN_BUDGET}"
        )
    return value
