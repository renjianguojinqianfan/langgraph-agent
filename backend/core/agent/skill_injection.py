"""#404: resolve explicitly selected skills into one round's user message."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any, Dict, List

from ..tools.skill_tool import _read_skill_text
from .inject import SkillEntry, discover_skills, split_frontmatter

SKILL_BODY_LIMIT = 8192
TRUNCATION_MARKER = "[truncated: 仅保留前 8192 字节]"


@dataclass(frozen=True)
class SkillInjection:
    """The frozen message text plus its checkpoint-safe audit snapshot."""

    content: str
    audit: tuple[Dict[str, Any], ...]

    def apply(self, user_text: str) -> str:
        return f"{self.content}\n\n{user_text}" if self.content else user_text


def selected_skill_names(names: List[str]) -> List[str]:
    """Trim and de-duplicate while preserving the caller's selection order."""
    selected: List[str] = []
    for value in names:
        name = value.strip()
        if name and name not in selected:
            selected.append(name)
    return selected


def resolve_skill_injection(
    names: List[str], home: Path, workspace: Path
) -> SkillInjection:
    """Read selected skills (both layers), returning empty input on no match.

    Unknown or unreadable names are request errors and never contain paths.
    Frontmatter is omitted, leaving only the trimmed skill body.
    """
    selected = selected_skill_names(names)
    if not selected:
        return SkillInjection("", ())
    entries = discover_skills(home, workspace, strict_names=set(selected))
    blocks: List[str] = []
    audit: List[Dict[str, Any]] = []
    for name in selected:
        matches = [entry for entry in entries if entry.name == name]
        if not matches:
            raise ValueError(f"unknown skill: {name}")
        for entry in matches:
            _append_entry(blocks, audit, entry)
    return SkillInjection("\n\n".join(blocks), tuple(audit))


def _append_entry(
    blocks: List[str], audit: List[Dict[str, Any]], entry: SkillEntry
) -> None:
    text = _read_skill_text(entry.path)
    if text is None:
        raise ValueError(f"unknown or unreadable skill: {entry.name}")
    meta, raw_body = split_frontmatter(text)
    # Discovery already parsed this exact file; a concurrent rewrite can race us.
    # Re-read only through the same strict path and refuse an unreadable result.
    if meta is None:
        raise ValueError(f"unknown or unreadable skill: {entry.name}")
    body = raw_body.strip()
    encoded = body.encode("utf-8")
    truncated = len(encoded) > SKILL_BODY_LIMIT
    retained = encoded
    if truncated:
        retained = encoded[:SKILL_BODY_LIMIT].decode("utf-8", errors="ignore").encode("utf-8")
        body = retained.decode("utf-8") + f"\n{TRUNCATION_MARKER}"
    label = escape(entry.name, quote=True)
    blocks.append(f'<skill name="{label}" layer="{entry.layer}">{body}</skill>')
    audit.append(
        {
            "name": entry.name,
            "layer": entry.layer,
            "bytes": len(retained),
            "truncated": truncated,
            "content_hash": hashlib.sha256(retained).hexdigest(),
        }
    )

