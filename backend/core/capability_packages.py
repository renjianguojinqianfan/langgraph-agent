"""Static capability-package manifest and preset combinations.

Packages declare owned tools, injection fragments, MCP wiring and sub-agent face
participation. Disabled packages are not instantiated or wired; module imports
are not promised. Presets are minimal, research and full.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, Mapping, Optional, Tuple

# Injection fragment id contributed by the skills package.
INJECTION_SKILLS = "skills"


@dataclass(frozen=True)
class CapabilityPackage:
    id: str
    tools: Tuple[str, ...] = ()
    injection: Tuple[str, ...] = ()
    connects_mcp: bool = False
    affects_subagent_face: bool = False


PACKAGES: Tuple[CapabilityPackage, ...] = (
    CapabilityPackage(
        id="files",
        tools=("read", "write", "edit", "ls", "glob", "grep"),
        affects_subagent_face=True,
    ),
    CapabilityPackage(id="shell", tools=("shell",)),
    CapabilityPackage(
        id="skills",
        tools=("load_skill",),
        injection=(INJECTION_SKILLS,),
        affects_subagent_face=True,
    ),
    CapabilityPackage(
        id="web-search",
        tools=("web_search",),
        affects_subagent_face=True,
    ),
    CapabilityPackage(id="subagent", tools=("spawn_subagent",)),
    CapabilityPackage(id="mcp", connects_mcp=True),
)

PACKAGE_BY_ID: Dict[str, CapabilityPackage] = {package.id: package for package in PACKAGES}
PACKAGE_IDS: FrozenSet[str] = frozenset(PACKAGE_BY_ID)

PRESETS: Dict[str, Tuple[str, ...]] = {
    "minimal": ("files", "shell"),
    "research": ("files", "shell", "skills", "web-search", "subagent", "mcp"),
    "full": tuple(package.id for package in PACKAGES),
}

DEFAULT_PRESET = "full"


def preset_names() -> Tuple[str, ...]:
    return tuple(PRESETS)


def resolve_packages(
    preset: str, overrides: Optional[Mapping[str, bool]] = None
) -> FrozenSet[str]:
    """Resolve a preset plus optional per-package overrides.

    Unknown presets or package ids raise ValueError at startup.
    """
    name = str(preset).strip() if preset is not None else ""
    if not name:
        raise ValueError(
            f"empty plugins preset; expected one of {sorted(preset_names())}. "
            "Set a known preset via data/plugins.json, the settings page "
            "「能力」section, or the plugins_preset fallback (env PLUGINS_PRESET, "
            "see .env.example)."
        )
    if name not in PRESETS:
        raise ValueError(
            f"unknown plugins preset {name!r}; expected one of "
            f"{sorted(preset_names())}. Fix data/plugins.json or the settings "
            "page 「能力」section, or set the plugins_preset fallback (env "
            "PLUGINS_PRESET, see .env.example)."
        )
    enabled = set(PRESETS[name])
    for package_id, flag in dict(overrides or {}).items():
        if package_id not in PACKAGE_BY_ID:
            raise ValueError(
                f"unknown capability package {package_id!r}; expected one of "
                f"{sorted(PACKAGE_IDS)}."
            )
        if flag:
            enabled.add(package_id)
        else:
            enabled.discard(package_id)
    return frozenset(enabled)


def validate_packages(packages: FrozenSet[str]) -> FrozenSet[str]:
    unknown = sorted(set(packages) - PACKAGE_IDS)
    if unknown:
        raise ValueError(
            f"unknown capability package(s) {unknown}; expected one of "
            f"{sorted(PACKAGE_IDS)}."
        )
    return frozenset(packages)


def enabled_tool_names(packages: FrozenSet[str]) -> FrozenSet[str]:
    names: set[str] = set()
    for package_id in packages:
        names.update(PACKAGE_BY_ID[package_id].tools)
    return frozenset(names)


def mounted_tool_names(
    packages: FrozenSet[str],
    *,
    subagent_enabled: bool = True,
    extra_names: Iterable[str] = (),
) -> FrozenSet[str]:
    """Return enabled static tools after the legacy sub-agent gate, plus dynamic names."""
    names = set(enabled_tool_names(packages))
    if not subagent_enabled:
        names.discard("spawn_subagent")
    names.update(extra_names)
    return frozenset(names)


def package_for_tool(tool_name: str) -> Optional[str]:
    for package in PACKAGES:
        if tool_name in package.tools:
            return package.id
    return None


def injection_fragments(packages: FrozenSet[str]) -> FrozenSet[str]:
    fragments: set[str] = set()
    for package_id in packages:
        fragments.update(PACKAGE_BY_ID[package_id].injection)
    return frozenset(fragments)


def mcp_package_enabled(packages: FrozenSet[str]) -> bool:
    return any(PACKAGE_BY_ID[package_id].connects_mcp for package_id in packages)


def subagent_package_enabled(packages: FrozenSet[str]) -> bool:
    return "subagent" in packages
