"""#364b: global runtime settings persisted in ``data/runtime.json``.

The first schema is intentionally tiny::

    {"schema_version": 1, "max_steps": 15}

Only ``max_steps`` lives here. Model/context settings stay on their existing
surfaces; #362 owns context budgets. The file is optional: when it is absent,
the process uses ``Settings.max_steps`` (env / default) and never creates an
empty file. Invalid content is a **readable fail-fast error** at startup (the
same posture as ``plugins_store``), with the path and a fix hint; the file is
never rewritten silently.

The store is read once at construction. The settings API updates the cache and
the file atomically, so the next round sees the new value without a restart;
agent runtimes already built keep the value they were built with.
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

SCHEMA_VERSION = 1
RUNTIME_FILE_NAME = "runtime.json"
#: Semantic floor: max_steps counts LLM calls per round. There is no documented
#: upper bound; the existing env value is intentionally unconstrained, so this
#: new write face must not invent one.
MIN_MAX_STEPS = 1


class RuntimeSettingsError(ValueError):
    """Unreadable / invalid ``data/runtime.json`` (readable startup error)."""


class RuntimeSettingsWriteError(Exception):
    """Persisting ``data/runtime.json`` failed (IO, not validation)."""


@dataclass(frozen=True)
class RuntimeSettingsSnapshot:
    """The effective setting plus where it came from."""

    max_steps: int
    source: str  # file | env | default
    exists: bool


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

    def save(self, max_steps: int) -> RuntimeSettingsSnapshot:
        """Validate + atomically write; cache updates only after the replace."""
        value = _validate_max_steps(max_steps)
        path = self.path
        payload = {"schema_version": SCHEMA_VERSION, "max_steps": value}
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        tmp: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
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
                self._snapshot = RuntimeSettingsSnapshot(
                    max_steps=value, source="file", exists=True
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
            source = "env" if "max_steps" in self.settings.model_fields_set else "default"
            # Keep the existing env value untouched, including unusual values;
            # this store only constrains values written through its own API.
            return RuntimeSettingsSnapshot(
                max_steps=int(self.settings.max_steps), source=source, exists=False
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
        if type(version) is not int or version != SCHEMA_VERSION:
            raise self._error(
                f"schema_version 必须是 {SCHEMA_VERSION}（当前 {version!r}）"
            )
        try:
            value = _validate_max_steps(raw.get("max_steps"))
        except RuntimeSettingsError as exc:
            raise self._error(str(exc)) from None
        return RuntimeSettingsSnapshot(max_steps=value, source="file", exists=True)

    def _error(self, detail: str) -> RuntimeSettingsError:
        path = self.path
        return RuntimeSettingsError(
            f"运行时设置 {path} 无效：{detail}。"
            f"修法：删除该文件回到 env/默认，或写成 "
            f'{{"schema_version": {SCHEMA_VERSION}, "max_steps": <正整数>}}；'
            "本进程不会自动重置或改写该文件。"
        )


def _validate_max_steps(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeSettingsError("max_steps 必须是整数")
    if value < MIN_MAX_STEPS:
        raise RuntimeSettingsError(f"max_steps 必须 >= {MIN_MAX_STEPS}")
    return value
