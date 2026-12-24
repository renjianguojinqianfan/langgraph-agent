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
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Tuple

#: Directory names pruned at any depth of the shell snapshot walk (plus the
#: ``.venv`` prefix). Ordinary files with these names are NOT excluded except
#: ``.git`` (the worktree gitfile).
SHELL_IGNORED_DIR_NAMES = frozenset(
    {".git", "venv", "node_modules", "dist", "__pycache__"}
)
SHELL_IGNORED_DIR_PREFIXES = (".venv",)

Signature = Tuple[int, int]  # (st_size, st_mtime_ns)


def is_ignored_shell_dir(name: str) -> bool:
    return name in SHELL_IGNORED_DIR_NAMES or name.startswith(
        SHELL_IGNORED_DIR_PREFIXES
    )


def is_ignored_shell_rel(rel: str) -> bool:
    """True when a resolved workspace-relative path sits under an ignored dir.

    Applied to the resolved path's parent components so a symlink alias like
    ``nm -> node_modules`` cannot smuggle ``node_modules/...`` into Changes.
    """
    parts = PurePosixPath(rel).parts
    return any(is_ignored_shell_dir(part) for part in parts[:-1])


def _collect_shell_files(root: Path) -> tuple[Dict[str, Path], bool]:
    """Return ``({rel_posix: resolved_file}, walk_complete)`` for regular files.

    Walk topology mirrors ``workspace_files._walk_files`` (which must stay
    untouched per spec): ``os.walk`` follows Windows junctions even with
    ``followlinks=False``, so directories are resolved before descending and
    cut when outside ``root`` or already visited. ``walk_complete`` is False
    when directory access/traversal failed — callers must not read missing
    entries of an incomplete walk as file deletions.
    """
    try:
        base = root.resolve()
        if not base.is_dir():
            return {}, False
    except OSError:
        return {}, False

    incomplete: List[OSError] = []
    visited_dirs: set[Path] = set()
    collected: Dict[str, Path] = {}
    for dirpath, dirnames, filenames in os.walk(
        base, followlinks=True, onerror=incomplete.append
    ):
        try:
            current = Path(dirpath).resolve()
        except OSError as exc:
            incomplete.append(exc)
            dirnames[:] = []
            continue
        if current != base and base not in current.parents:
            dirnames[:] = []
            continue
        if current in visited_dirs:
            # Cycle / duplicate link guard is intentional pruning, not an error.
            dirnames[:] = []
            continue
        visited_dirs.add(current)

        kept: List[str] = []
        for name in dirnames:
            if is_ignored_shell_dir(name):
                continue
            try:
                candidate = (current / name).resolve()
            except OSError as exc:
                incomplete.append(exc)
                continue
            if candidate != base and base not in candidate.parents:
                continue
            if candidate in visited_dirs:
                continue
            kept.append(name)
        dirnames[:] = kept

        for name in filenames:
            if name == ".git":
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
                rel = resolved_file.relative_to(base).as_posix()
            except FileNotFoundError:
                continue
            except ValueError:
                continue
            except OSError as exc:
                incomplete.append(exc)
                continue
            if is_ignored_shell_rel(rel):
                continue
            collected[rel] = resolved_file
    return collected, not incomplete


def read_before_snapshot(
    root: Path, *, max_file_bytes: int, byte_budget: int
) -> tuple[Dict[str, Signature], Dict[str, bytes], bool]:
    """Pre-shell ``(signatures, before_bytes, pre_complete)`` in sorted order.

    Only files of ``size <= max_file_bytes`` within ``byte_budget`` have their
    bytes cached; a file that changed while its bytes were being read keeps the
    post-read signature and NO cached bytes so callers degrade to ``oversized``
    instead of pairing new bytes with a stale signature. ``pre_complete`` is
    False when traversal or a non-ENOENT ``stat`` failed — callers must then
    not read missing entries as files newly created by the shell.
    """
    files, complete = _collect_shell_files(root)
    pre_complete = complete
    signatures: Dict[str, Signature] = {}
    before_bytes: Dict[str, bytes] = {}
    used = 0
    for rel in sorted(files):
        path = files[rel]
        try:
            st1 = path.stat()
        except FileNotFoundError:
            continue
        except OSError:
            pre_complete = False
            continue
        if not stat.S_ISREG(st1.st_mode):
            continue
        sig1 = (st1.st_size, st1.st_mtime_ns)
        signatures[rel] = sig1
        if st1.st_size > max_file_bytes or used + st1.st_size > byte_budget:
            continue
        try:
            data = path.read_bytes()
            st2 = path.stat()
        except FileNotFoundError:
            continue
        except OSError:
            continue
        if (
            (st2.st_size, st2.st_mtime_ns) == sig1
            and len(data) == st2.st_size
        ):
            before_bytes[rel] = data
            used += len(data)
        else:
            signatures[rel] = (st2.st_size, st2.st_mtime_ns)
    return signatures, before_bytes, pre_complete


def read_post_signatures(root: Path) -> tuple[Dict[str, Signature], bool]:
    """Post-shell ``(signatures, walk_complete)``; never reads file contents."""
    files, complete = _collect_shell_files(root)
    walk_complete = complete
    signatures: Dict[str, Signature] = {}
    for rel, path in files.items():
        try:
            st = path.stat()
        except FileNotFoundError:
            continue
        except OSError:
            walk_complete = False
            continue
        if stat.S_ISREG(st.st_mode):
            signatures[rel] = (st.st_size, st.st_mtime_ns)
    return signatures, walk_complete


def read_post_file(
    path: Optional[Path], max_file_bytes: int
) -> tuple[Optional[bytes], bool]:
    """Return ``(after, degraded)`` for a changed file present in post snapshot.

    ``degraded=True`` means ``after`` bytes are unavailable (file larger than
    ``max_file_bytes`` or read/stat failed) and the caller must flag
    ``oversized`` rather than writing a bogus diff or fake deletion.
    ``(None, False)`` is returned ONLY when the path is confirmed gone or no
    longer a regular file inside the workspace.
    """
    if path is None:
        return None, False
    try:
        st = path.stat()
    except FileNotFoundError:
        return None, False
    except OSError:
        return None, True
    if not stat.S_ISREG(st.st_mode):
        return None, False
    if st.st_size > max_file_bytes:
        return None, True
    try:
        return path.read_bytes(), False
    except OSError:
        return None, True
