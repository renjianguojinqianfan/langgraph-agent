"""P1-A′ context injection layer (spec ``docs/specs/p1-a-prime-context-injection.md`` §三).

The agent cold-starts with amnesia: project conventions (AGENTS.md), the
available-skills catalogue and the environment facts only exist on disk — not
injecting them means the model never sees them. This module builds that block
with pure, deterministic functions; :class:`~backend.core.agent.nodes.AgentRuntime`
calls :func:`build_inject_block` once per task and reuses the result for every
LLM call (task-level cache).

Discovery chain — exactly two layers: ``{home}/.agents/AGENTS.md`` (home layer,
first) then ``{workspace}/AGENTS.md`` (the task's directory from the runtime
context, falling back to settings ``artifacts_path``, last). Drive roots and
intermediate directories are never read, and only the literal ``AGENTS.md``
filename is recognised. Skills share the same two-layer shape:
``{layer}/.agents/skills/*/SKILL.md``.
"""

from __future__ import annotations

import platform
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from ...config import Settings
from ..runtime_context import workspace_root

#: Section anchors — asserted verbatim by the tests (public contract of the block).
AGENTS_SECTION = "# Project Instructions (AGENTS.md)"
SKILLS_SECTION = "# Available Skills"
ENV_SECTION = "# Environment"

#: Skills-budget fallback for settings fakes that predate the field.
_DEFAULT_SKILLS_BUDGET = 4000

#: Layout of a skills layer relative to its root: ``{root}/.agents/skills``.
SKILLS_LAYER_SUBPATH = Path(".agents") / "skills"


def build_inject_block(
    settings: Settings,
    *,
    home_dir: Optional[Path] = None,
    include_skills: bool = True,
) -> str:
    """Assemble the task-level injection block.

    ``home_dir`` defaults to ``Path.home()`` and is parameterised so tests can
    point it at a throwaway directory. Returns ``""`` when every section is
    empty; otherwise the block starts with a blank line (``"\\n\\n"``) so
    callers can append it to the system prompt verbatim.
    """
    sandbox_root = Path(workspace_root(settings)).resolve()
    home = Path(home_dir) if home_dir is not None else Path.home()
    budget = int(getattr(settings, "context_inject_skills_budget", _DEFAULT_SKILLS_BUDGET))
    sections = [
        _render_agents_md(home, sandbox_root),
        _render_env_facts(sandbox_root),
    ]
    if include_skills:
        # D-56: the skills capability package owns this fragment; when it is
        # disabled the catalogue is never injected (AGENTS/env stay untouched).
        sections.insert(1, _render_skills(home, sandbox_root, budget))
    parts = [s for s in sections if s]
    if not parts:
        return ""
    return "\n\n" + "\n\n".join(parts)


@dataclass(frozen=True)
class SkillEntry:
    """One discoverable ``SKILL.md``.

    Shared by the injection catalogue (P1-A′) and the ``load_skill`` tool
    (P1-A) — the single source of truth for the two-layer skills discovery.
    """

    layer: str  # "home" | "workspace"
    name: str  # frontmatter ``name``, stripped; guaranteed non-empty
    description: str  # frontmatter ``description``; missing / non-string -> ""
    path: Path  # the SKILL.md path


def discover_skills(
    home_dir: Path,
    sandbox_root: Path,
    *,
    strict_names: Optional[set[str]] = None,
) -> List[SkillEntry]:
    """Enumerate the two skills layers (home first, then workspace root).

    Layer-internal order is by directory name; an entry is returned only when
    its frontmatter parses to a non-empty string ``name``. A missing directory
    or an unreadable / undecodable file counts as absent (no warnings).
    Explicit callers may pass ``strict_names``: an invalid file whose directory
    name is selected becomes a readable ValueError instead of a silent miss.
    """
    entries: List[SkillEntry] = []
    for layer, root in (
        ("home", home_dir / SKILLS_LAYER_SUBPATH),
        ("workspace", sandbox_root / SKILLS_LAYER_SUBPATH),
    ):
        for skill_dir in _sorted_subdirs(root):
            entry = _skill_entry(skill_dir / "SKILL.md", layer)
            if entry is not None:
                entries.append(entry)
            elif strict_names and skill_dir.name in strict_names:
                raise ValueError(f"unknown or unreadable skill: {skill_dir.name}")
    return entries


# ── internals ────────────────────────────────────────────────────────────────
def _read_text(path: Path) -> Optional[str]:
    """Read a UTF-8 text file; missing/undecodable counts as an absent layer."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _render_agents_md(home_dir: Path, sandbox_root: Path) -> str:
    """Two-layer AGENTS.md merge (home first, workspace root last; no dedupe)."""
    entries: List[str] = []
    for path in (home_dir / ".agents" / "AGENTS.md", sandbox_root / "AGENTS.md"):
        text = _read_text(path)
        if text is None:
            continue
        entries.append(f"## {path}\n{text}")
    if not entries:
        return ""
    return f"{AGENTS_SECTION}\n" + "\n".join(entries)


def _render_skills(home_dir: Path, sandbox_root: Path, budget: int) -> str:
    """Two-layer skills catalogue rendered as ``- {name}: {description}`` cards."""
    cards = [
        f"- {entry.name}: {entry.description}"
        for entry in discover_skills(home_dir, sandbox_root)
        if entry.description
    ]
    kept = _fit_budget(cards, budget)
    if not kept:
        return ""
    return f"{SKILLS_SECTION}\n" + "\n".join(kept)


def _sorted_subdirs(root: Path) -> List[Path]:
    """Sub-directories of ``root`` by name (missing directory -> empty list)."""
    try:
        return sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name)
    except OSError:
        return []


def _skill_entry(path: Path, layer: str) -> Optional[SkillEntry]:
    """Parse one ``SKILL.md`` into a :class:`SkillEntry`, or ``None`` to skip it.

    Only frontmatter with a non-empty string ``name`` makes an entry; the
    description is optional (an entry without one stays loadable through the
    P1-A tool but is left out of the catalogue). Missing or invalid frontmatter
    drops the entry — deterministic tolerance, no guessed defaults.
    """
    text = _read_text(path)
    if text is None:
        return None
    meta = _frontmatter(text)
    if meta is None:
        return None
    name = meta.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    description = meta.get("description")
    return SkillEntry(
        layer=layer,
        name=name.strip(),
        description=description.strip() if isinstance(description, str) else "",
        path=path,
    )


def _frontmatter(text: str) -> Optional[Dict[str, Any]]:
    """The leading ``---`` YAML block as a mapping (missing/invalid -> ``None``)."""
    return split_frontmatter(text)[0]


def split_frontmatter(text: str) -> tuple[Optional[Dict[str, Any]], str]:
    """Return leading metadata and the exact remaining body, sharing boundaries."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            try:
                data = yaml.safe_load("\n".join(lines[1:i]))
            except Exception:
                return None, text
            return (data if isinstance(data, dict) else None), "\n".join(lines[i + 1 :])
    return None, text


def _fit_budget(cards: List[str], budget: int) -> List[str]:
    """Longest prefix whose rendered-card length sum fits ``budget``.

    Cards are counted by their own text length; over-budget drops whole cards
    from the tail until the sum fits, so a single over-budget card is dropped
    too and the catalogue may end up empty.
    """
    kept: List[str] = []
    total = 0
    for card in cards:
        if total + len(card) > budget:
            break
        kept.append(card)
        total += len(card)
    return kept


def _render_env_facts(sandbox_root: Path) -> str:
    """The three environment facts (sandbox root / OS / date); never trimmed."""
    return (
        f"{ENV_SECTION}\n"
        f"- Sandbox root: {sandbox_root}\n"
        f"- OS: {platform.system()}\n"
        f"- Date: {date.today().isoformat()}"
    )
