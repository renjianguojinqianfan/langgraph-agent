"""Pre/post filesystem snapshots for one shell call (#400).

Split out of :mod:`backend.services.changes` (same pattern as
``changes_diff.py``): this module only walks the workspace and reads bounded
``before`` bytes. It never touches the sidecar store, and never relies on git
— the shell's working directory is not required to be a repository.

Contract: ``docs/specs/workspace-files-changes-ui.md`` §5.1 (shell 快照契约).
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

#: Directory names pruned at any depth of the shell snapshot walk. Deliberately
#: narrow: build outputs under other names are governed by the byte budgets.
SHELL_IGNORED_DIR_NAMES = frozenset(
    {".git", "node_modules", "dist", "__pycache__"}
)
SHELL_IGNORED_DIR_PREFIXES = (".venv",)

Signature = Tuple[int, int]  # (st_size, st_mtime_ns)


def is_ignored_shell_dir(name: str) -> bool:
    return name in SHELL_IGNORED_DIR_NAMES or name.startswith(
        SHELL_IGNORED_DIR_PREFIXES
    )


@dataclass(frozen=True)
class ShellSnapshot:
    """One side of a shell window.

    ``signatures`` covers every non-ignored regular file; ``before_bytes`` only
    holds files whose content was small enough and within the pre-read budget.
    A key in ``signatures`` but not in ``before_bytes`` is a file whose prior
    bytes are unavailable — its ``before_oversized`` degradation is derived by
    the caller from that membership.
    """

    signatures: Dict[str, Signature] = field(default_factory=dict)
    before_bytes: Dict[str, bytes] = field(default_factory=dict)


def _walk_shell_files(root: Path) -> Iterator[tuple[Path, str]]:
    """Yield ``(path, rel_posix)`` for non-ignored regular files under ``root``.

    Like ``workspace_files._walk_files``: ``os.walk`` follows Windows junctions
    even with ``followlinks=False``, so every directory is resolved before
    descending and cut when it leaves ``root`` or was already visited. Only
    ``.git`` among special file names is skipped (worktree gitfile).
    """
    try:
        base = root.resolve()
        if not base.is_dir():
            return
    except OSError:
        return

    visited_dirs: set[Path] = set()
    for dirpath, dirnames, filenames in os.walk(base, followlinks=True):
        try:
            current = Path(dirpath).resolve()
        except OSError:
            dirnames[:] = []
            continue
        if current != base and base not in current.parents:
            dirnames[:] = []
            continue
        if current in visited_dirs:
            dirnames[:] = []
            continue
        visited_dirs.add(current)

        kept: List[str] = []
        for name in dirnames:
            if is_ignored_shell_dir(name):
                continue
            try:
                candidate = (current / name).resolve()
            except OSError:
                continue
            if candidate != base and base not in candidate.parents:
                continue
            if candidate in visited_dirs:
                continue
            kept.append(name)
        dirnames[:] = kept

        for name in filenames:
            if name == ".git" or is_ignored_shell_dir(name):
                continue
            lexical = current / name
            try:
                mode = lexical.lstat().st_mode
                if stat.S_ISREG(mode):
                    resolved_file = lexical
                elif stat.S_ISLNK(mode):
                    target = lexical.resolve()
                    if target != base and base not in target.parents:
                        continue
                    if not target.is_file():
                        continue
                    resolved_file = target
                else:
                    continue
            except OSError:
                continue
            try:
                rel = resolved_file.relative_to(base).as_posix()
            except ValueError:
                continue
            yield resolved_file, rel


def snapshot_shell_workspace(
    root: Path,
    *,
    max_file_bytes: int,
    byte_budget: int,
    capture_bytes: bool = True,
) -> ShellSnapshot:
    """Snapshot file signatures and (optionally) bounded ``before`` bytes.

    Entries are processed in sorted relative-path order so the byte budget is
    spent deterministically. Post snapshots pass ``capture_bytes=False``: only
    signatures are needed to find changed paths, and their current bytes are
    read afterwards only for paths that actually changed.
    """
    snapshot = ShellSnapshot()
    entries = sorted(_walk_shell_files(root), key=lambda item: item[1])
    used = 0
    for path, rel in entries:
        try:
            st = path.stat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        snapshot.signatures[rel] = (st.st_size, st.st_mtime_ns)
        if not capture_bytes or st.st_size > max_file_bytes:
            continue
        if used + st.st_size > byte_budget:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if len(data) != st.st_size:
            # Changed under us mid-read: keep bytes out rather than pair them
            # with a stale signature.
            continue
        snapshot.before_bytes[rel] = data
        used += len(data)
    return snapshot


def post_file_bytes(path: Optional[Path], max_file_bytes: int) -> Tuple[Optional[bytes], bool]:
    """Read a changed file's current bytes -> ``(after, after_oversized)``.

    ``None`` path means it could not be safely resolved inside the workspace;
    a vanished file yields ``(None, False)`` so the caller settles deletion.
    """
    if path is None:
        return None, False
    try:
        if not path.is_file():
            return None, False
        if path.stat().st_size > max_file_bytes:
            return None, True
        return path.read_bytes(), False
    except OSError:
        return None, False
