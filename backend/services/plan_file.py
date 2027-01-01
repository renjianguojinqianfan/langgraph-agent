"""The task workspace's .qianfan/plans/<task_id>.md is the plan source of truth.

The model writes it in plan mode; the system reads it at round start and after
compression, so a mid-round edit takes effect in the next round.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional


class PlanError(RuntimeError):
    """The plan exists but is not valid UTF-8 Markdown."""


class PlanIOError(PlanError):
    """The plan exists but the OS refused the read, usually due to a transient lock."""


PLAN_DIR = Path(".qianfan") / "plans"
GITIGNORE = "*\n"
PLAN_OPEN = "<qianfan-plan>"
PLAN_CLOSE = "</qianfan-plan>"
PLAN_MESSAGE_PREFIX = "[qianfan-plan]"
PLAN_MESSAGE_RULE = "以计划文件当前内容为准，与早先消息冲突时按计划做。"
PLAN_MAX_CHARS = 100_000
PLAN_MESSAGE_MAX_CHARS = 20_000
# Frontend and backend match this whole sentence, not merely its prefix.
PLAN_NOTE_PREFIX = "计划已更新到"
PLAN_NOTE_RE = re.compile(r"^计划已更新到第 \d+ 版。$")


def plan_path(workspace: Path, task_id: str) -> Path:
    root = Path(workspace).resolve()
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", task_id) or "task"
    candidate = (root / PLAN_DIR / f"{safe}.md").resolve()
    if root not in candidate.parents:
        raise ValueError(f"plan path escapes the workspace: {task_id!r}")
    return candidate


def ensure_gitignore(workspace: Path) -> None:
    qianfan = Path(workspace) / ".qianfan"
    try:
        qianfan.mkdir(parents=True, exist_ok=True)
        gitignore = qianfan / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text(GITIGNORE, encoding="utf-8")
    except OSError:
        pass


def read_plan(workspace: Path, task_id: str) -> str:
    """Return plan text; only a missing file returns an empty string.

    Decode failures raise PlanError and other I/O failures raise PlanIOError.
    """
    path = plan_path(workspace, task_id)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except UnicodeDecodeError as exc:
        raise PlanError(f"plan file is not valid UTF-8: {path}") from exc
    except OSError as exc:
        raise PlanIOError(
            f"plan file cannot be read ({type(exc).__name__}: {exc}): {path}"
        ) from exc
    if text.strip():
        ensure_gitignore(workspace)
    return text


def write_plan(workspace: Path, task_id: str, text: str) -> None:
    if len(text) > PLAN_MAX_CHARS:
        raise ValueError(f"plan is too long ({len(text)} > {PLAN_MAX_CHARS} chars)")
    path = plan_path(workspace, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    qianfan = path.parent.parent
    gitignore = qianfan / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(GITIGNORE, encoding="utf-8")
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def plan_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def plan_note_text(version: int) -> str:
    return f"{PLAN_NOTE_PREFIX}第 {version} 版。"


def is_plan_note(content: Any) -> bool:
    return bool(PLAN_NOTE_RE.fullmatch(str(content or "").strip()))


def extract_plan(content: str) -> Optional[str]:
    raw = content or ""
    start = raw.find(PLAN_OPEN)
    if start < 0:
        return None
    end = raw.find(PLAN_CLOSE, start + len(PLAN_OPEN))
    if end < 0:
        return None
    text = raw[start + len(PLAN_OPEN) : end].strip()
    return text or None


def is_plan_message(content: Any) -> bool:
    text = str(content or "").lstrip()
    return text.startswith(PLAN_MESSAGE_PREFIX) and PLAN_MESSAGE_RULE in text


def render_plan_message(text: str) -> str:
    if len(text) > PLAN_MESSAGE_MAX_CHARS:
        text = text[:PLAN_MESSAGE_MAX_CHARS] + "\n\n…（计划过长，已截断；完整内容见计划文件）"
    return f"{PLAN_MESSAGE_PREFIX}\n{PLAN_MESSAGE_RULE}\n\n{text}"


def strip_plan_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        m
        for m in messages
        if not (m.get("role") == "user" and is_plan_message(m.get("content")))
    ]


def sync_plan_message(messages: List[Dict[str, Any]], text: str) -> bool:
    """Keep exactly one current user-role plan message at the end of the list.

    Returns whether the list changed; tool results with the same prefix are untouched.
    """
    filtered = [
        m
        for m in messages
        if not (m.get("role") == "user" and is_plan_message(m.get("content")))
    ]
    changed = len(filtered) != len(messages)
    if text.strip():
        filtered.append({"role": "user", "content": render_plan_message(text)})
        changed = True
    if changed:
        messages[:] = filtered
    return changed
