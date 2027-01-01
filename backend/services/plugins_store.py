"""Persist and resolve the global data/plugins.json capability configuration.

Schema: {"preset": "minimal|research|full", "overrides": {"<package-id>": bool}}.
Priority is CLI --preset > plugins.json > Settings.plugins_preset > full;
overrides apply on top. Missing files use full without overrides, while malformed
files fail startup. Saved changes require a restart.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from ..config import Settings
from ..core.capability_packages import (
    DEFAULT_PRESET,
    PACKAGE_BY_ID,
    PACKAGE_IDS,
    PACKAGES,
    PRESETS,
    mounted_tool_names,
    preset_names,
    resolve_packages,
)

PLUGIN_PRESET_OVERRIDE_ENV = "QIANFAN_PLUGIN_PRESET_OVERRIDE"

PLUGINS_FILE_NAME = "plugins.json"

# Serialize writers and use unique temp names for concurrent saves.
_SAVE_LOCK = threading.Lock()


class PluginsConfigError(ValueError):
    """The plugins configuration is unreadable or invalid."""


class PluginsWriteError(Exception):
    """Persisting plugins.json failed after validation, due to an I/O error."""


@dataclass(frozen=True)
class SavedPluginsConfig:
    preset: str
    overrides: Dict[str, bool]
    exists: bool


@dataclass(frozen=True)
class EffectivePluginsConfig:
    preset: str
    overrides: Dict[str, bool]
    packages: frozenset[str]
    tools: frozenset[str]
    source: str
    saved: SavedPluginsConfig


def plugins_path(settings: Settings) -> Path:
    return settings.data_path / PLUGINS_FILE_NAME


def _fix_hint(settings: Settings) -> str:
    path = plugins_path(settings)
    return (
        f"修法：删除 {path} 回到默认 full，或在设置页/PUT /api/plugins 重新保存；"
        "然后重启后台生效。"
    )


def _read_raw(settings: Settings) -> Optional[dict]:
    path = plugins_path(settings)
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise PluginsConfigError(
            f"能力包配置 {path} 不是 UTF-8 文本（{exc}）。{_fix_hint(settings)}"
        ) from None
    except OSError as exc:
        raise PluginsConfigError(
            f"无法读取能力包配置 {path}：{exc}. {_fix_hint(settings)}"
        ) from None
    try:
        raw = json.loads(text)
    except ValueError:
        raise PluginsConfigError(
            f"能力包配置 {path} 不是合法 JSON。{_fix_hint(settings)}"
        ) from None
    if not isinstance(raw, dict):
        raise PluginsConfigError(
            f"能力包配置 {path} 必须是 JSON 对象。{_fix_hint(settings)}"
        )
    return raw


def _validate_overrides(settings: Settings, value: object) -> Dict[str, bool]:
    if not isinstance(value, dict):
        raise PluginsConfigError(
            f"能力包配置 {plugins_path(settings)} 的 overrides 必须是 JSON 对象。"
            f"{_fix_hint(settings)}"
        )
    overrides: Dict[str, bool] = {}
    for package_id, flag in value.items():
        if package_id not in PACKAGE_BY_ID:
            raise PluginsConfigError(
                f"能力包配置 {plugins_path(settings)} 含未知能力包 {package_id!r}；"
                f"可选值：{sorted(PACKAGE_IDS)}。{_fix_hint(settings)}"
            )
        if not isinstance(flag, bool):
            raise PluginsConfigError(
                f"能力包配置 {plugins_path(settings)} 的 overrides[{package_id!r}] "
                f"必须是 true / false，实际是 {type(flag).__name__}。"
                f"{_fix_hint(settings)}"
            )
        overrides[package_id] = flag
    return overrides


def _validate_preset_and_overrides(
    settings: Settings, preset: object, overrides: object
) -> tuple[str, Dict[str, bool]]:
    if not isinstance(preset, str):
        raise PluginsConfigError(
            f"能力包配置 {plugins_path(settings)} 的 preset 必须是字符串。"
            f"{_fix_hint(settings)}"
        )
    normalized = preset.strip()
    clean_overrides = _validate_overrides(settings, overrides)
    try:
        resolve_packages(normalized, clean_overrides)
    except ValueError as exc:
        raise PluginsConfigError(
            f"能力包配置 {plugins_path(settings)} 无效：{exc} {_fix_hint(settings)}"
        ) from None
    return normalized, clean_overrides


def load_plugins_config(settings: Settings) -> SavedPluginsConfig:
    """Load plugins.json; only a missing file uses full with no overrides.

    Invalid content raises PluginsConfigError with the path and a fix hint.
    """
    raw = _read_raw(settings)
    if raw is None:
        return SavedPluginsConfig(preset=DEFAULT_PRESET, overrides={}, exists=False)
    if "preset" not in raw:
        raise PluginsConfigError(
            f"能力包配置 {plugins_path(settings)} 缺少 preset 字段。"
            f"{_fix_hint(settings)}"
        )
    preset, overrides = _validate_preset_and_overrides(
        settings, raw.get("preset"), raw.get("overrides", {})
    )
    return SavedPluginsConfig(preset=preset, overrides=overrides, exists=True)


def save_plugins_config(
    settings: Settings, preset: str, overrides: Optional[Dict[str, bool]] = None
) -> SavedPluginsConfig:
    """Validate and atomically replace plugins.json.

    Invalid requests never touch the existing file.
    """
    clean_overrides = dict(overrides or {})
    preset, clean_overrides = _validate_preset_and_overrides(
        settings, preset, clean_overrides
    )
    path = plugins_path(settings)
    payload = {"preset": preset, "overrides": clean_overrides}
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp: Optional[Path] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _SAVE_LOCK:
            fd, tmp_name = tempfile.mkstemp(
                prefix=f"{path.name}.", suffix=".tmp", dir=str(path.parent)
            )
            tmp = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            # Windows AV scanners or concurrent readers can briefly hold the target open.
            for attempt in range(5):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
    except OSError as exc:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        raise PluginsWriteError(
            f"保存失败：{exc}；旧文件未被修改（{path}）。"
            "修法：确认 data/ 可写 / 磁盘空间后重试。"
        ) from None
    return SavedPluginsConfig(preset=preset, overrides=clean_overrides, exists=True)


def resolve_effective_plugins(
    settings: Settings, *, preset_override: Optional[str] = None
) -> EffectivePluginsConfig:
    """Resolve effective packages using CLI > file > environment > default priority."""
    saved = load_plugins_config(settings)
    override = (
        preset_override
        if preset_override is not None
        else os.environ.get(PLUGIN_PRESET_OVERRIDE_ENV)
    )
    if override is not None:
        preset = str(override)
        source = "cli"
    elif saved.exists:
        preset = saved.preset
        source = "file"
    else:
        configured = settings.plugins_preset
        if configured is None or not str(configured).strip():
            raise PluginsConfigError(
                "PLUGINS_PRESET 为空/空白；"
                f"expected one of {sorted(preset_names())}. "
                "请设置 minimal / research / full 之一，或删除该变量使用默认 full；"
                "也可以创建 data/plugins.json / 在设置页「能力」区保存。"
            )
        preset = str(configured)
        source = "env"
    overrides = dict(saved.overrides) if saved.exists else {}
    try:
        packages = resolve_packages(preset, overrides)
    except ValueError as exc:
        if source == "cli":
            context = "CLI --preset"
        elif source == "file":
            context = f"配置文件 {plugins_path(settings)}"
        else:
            context = "PLUGINS_PRESET"
        raise PluginsConfigError(
            f"能力包配置无效（来源：{context}）：{exc} {_fix_hint(settings)}"
        ) from None
    return EffectivePluginsConfig(
        preset=preset.strip(),
        overrides=overrides,
        packages=packages,
        tools=mounted_tool_names(
            packages, subagent_enabled=settings.subagent_enabled
        ),
        source=source,
        saved=saved,
    )


def restart_required(active: EffectivePluginsConfig, saved: SavedPluginsConfig) -> bool:
    """Return whether a saved file differs from the running configuration."""
    if not saved.exists:
        return False
    return (active.preset, dict(active.overrides)) != (
        saved.preset,
        dict(saved.overrides),
    )


def presets_catalog() -> List[dict]:
    return [
        {"id": preset_id, "packages": list(PRESETS[preset_id])}
        for preset_id in preset_names()
    ]


def packages_catalog() -> List[dict]:
    return [
        {
            "id": package.id,
            "tools": list(package.tools),
            "connects_mcp": package.connects_mcp,
            "affects_subagent_face": package.affects_subagent_face,
        }
        for package in PACKAGES
    ]
