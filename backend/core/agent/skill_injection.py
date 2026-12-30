"""#404: resolve explicitly selected skills into one round's user message."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any, Dict, List

from .inject import SkillEntry, discover_skills, read_skill_text, split_frontmatter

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
    """Read selected skills (both layers) and omit their frontmatter.

    An unknown name, or one with no readable layer, raises ``ValueError``
    without exposing paths. An unreadable layer counts as absent, matching
    ``load_skill``; frontmatter is omitted, leaving only the trimmed body.
    """
    selected = selected_skill_names(names)
    if not selected:
        return SkillInjection("", ())
    entries = discover_skills(home, workspace)
    blocks: List[str] = []
    audit: List[Dict[str, Any]] = []
    for name in selected:
        matches = [entry for entry in entries if entry.name == name]
        if not matches:
            raise ValueError(f"unknown skill: {name}")
        appended = 0
        for entry in matches:
            appended += _append_entry(blocks, audit, entry)
        if not appended:
            raise ValueError(f"unknown skill: {name}")
    return SkillInjection("\n\n".join(blocks), tuple(audit))


def _append_entry(
    blocks: List[str], audit: List[Dict[str, Any]], entry: SkillEntry
) -> int:
    text = read_skill_text(entry.path)
    if text is None:
        return 0
    meta, raw_body = split_frontmatter(text)
    # Discovery already parsed this file; a concurrent rewrite may remove it or
    # change its identity before the body is appended.
    name = meta.get("name") if meta is not None else None
    if not isinstance(name, str) or name.strip() != entry.name:
        return 0
    body = raw_body.strip()
    encoded = body.encode("utf-8")
    truncated = len(encoded) > SKILL_BODY_LIMIT
    if truncated:
        body = encoded[:SKILL_BODY_LIMIT].decode("utf-8", errors="ignore")
        retained = body.encode("utf-8")
        body = f"{body}\n{TRUNCATION_MARKER}"
    else:
        retained = encoded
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
    return 1
