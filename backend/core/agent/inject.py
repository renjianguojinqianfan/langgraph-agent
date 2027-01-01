"""Build the task-level context-injection block.

Discovery reads only the home and workspace layers: .agents/AGENTS.md then
workspace AGENTS.md, plus each layer's .agents/skills/*/SKILL.md catalogue.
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

AGENTS_SECTION = "# Project Instructions (AGENTS.md)"
SKILLS_SECTION = "# Available Skills"
ENV_SECTION = "# Environment"

# Fallback for settings fakes created before the budget field existed.
_DEFAULT_SKILLS_BUDGET = 4000

SKILLS_LAYER_SUBPATH = Path(".agents") / "skills"


def build_inject_block(
    settings: Settings,
    *,
    home_dir: Optional[Path] = None,
    include_skills: bool = True,
) -> str:
    """Assemble the task-level block, returning an empty string when no section exists.

    Non-empty blocks start with a blank line for direct system-prompt appending.
    """
    sandbox_root = Path(workspace_root(settings)).resolve()
    home = Path(home_dir) if home_dir is not None else Path.home()
    budget = int(getattr(settings, "context_inject_skills_budget", _DEFAULT_SKILLS_BUDGET))
    sections = [
        _render_agents_md(home, sandbox_root),
        _render_env_facts(sandbox_root),
    ]
    if include_skills:
        sections.insert(1, _render_skills(home, sandbox_root, budget))
    parts = [s for s in sections if s]
    if not parts:
        return ""
    return "\n\n" + "\n\n".join(parts)


@dataclass(frozen=True)
class SkillEntry:
    layer: str
    name: str
    description: str
    path: Path


def discover_skills(home_dir: Path, sandbox_root: Path) -> List[SkillEntry]:
    """Discover home then workspace skills in directory-name order.

    Unreadable files and frontmatter without a non-empty string name are absent.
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
    return entries


def read_skill_text(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _render_agents_md(home_dir: Path, sandbox_root: Path) -> str:
    entries: List[str] = []
    for path in (home_dir / ".agents" / "AGENTS.md", sandbox_root / "AGENTS.md"):
        text = read_skill_text(path)
        if text is None:
            continue
        entries.append(f"## {path}\n{text}")
    if not entries:
        return ""
    return f"{AGENTS_SECTION}\n" + "\n".join(entries)


def _render_skills(home_dir: Path, sandbox_root: Path, budget: int) -> str:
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
    try:
        return sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name)
    except OSError:
        return []


def _skill_entry(path: Path, layer: str) -> Optional[SkillEntry]:
    text = read_skill_text(path)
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
    return split_frontmatter(text)[0]


def split_frontmatter(text: str) -> tuple[Optional[Dict[str, Any]], str]:
    """Return leading YAML metadata and the exact remaining body."""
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
    kept: List[str] = []
    total = 0
    for card in cards:
        if total + len(card) > budget:
            break
        kept.append(card)
        total += len(card)
    return kept


def _render_env_facts(sandbox_root: Path) -> str:
    return (
        f"{ENV_SECTION}\n"
        f"- Sandbox root: {sandbox_root}\n"
        f"- OS: {platform.system()}\n"
        f"- Date: {date.today().isoformat()}"
    )
