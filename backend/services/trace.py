"""Append-only per-task JSONL traces mirroring EventBus events.

Attach before the first event; close writes ``trace_end``. Model-call records
use :meth:`TraceRecorder.log_event` and stay log-only. Writes are lock-guarded
and flushed in publish order. The EventBus swallows subscriber failures, so
serialization/I/O losses are counted, the first is logged with its traceback,
and close logs one loss summary; ``trace_end`` guards I/O only (#260).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import IO, Any, Callable, Dict

from ..config import Settings
from ..utils.logging import get_logger
from .event_bus import Event, EventBus

logger = get_logger("trace")


class TraceRecorder:
    """Append-only JSONL recorder bound to an :class:`EventBus`."""

    def __init__(self, settings: Settings) -> None:
        self._dir: Path = settings.trace_path
        self._dir.mkdir(parents=True, exist_ok=True)
        self._files: Dict[str, IO[str]] = {}  # task_id -> open file handle
        self._cbs: Dict[str, Callable[[Event], None]] = {}
        self._buses: Dict[str, EventBus] = {}
        self._lock = threading.Lock()
        #: Per-era event losses, guarded by ``_lock`` and popped by close (#260).
        self.write_failures: Dict[str, int] = {}

    def attach(self, event_bus: EventBus, task_id: str) -> None:
        """Subscribe to ``event_bus`` for ``task_id`` and open its JSONL file.

        A concurrent :meth:`close` may win the race; the stale subscription is
        then removed before returning, so no callback outlives the closed era.
        """
        with self._lock:
            if task_id in self._files:
                return  # already attached (idempotent)
            fh = (self._dir / f"{task_id}.jsonl").open("a", encoding="utf-8")
            self._files[task_id] = fh
            self._buses[task_id] = event_bus

            def _cb(event: Event, _tid: str = task_id) -> None:
                self._on_event(_tid, event)

            self._cbs[task_id] = _cb
        # Subscribe outside the lock; dropping the snapshot avoids duplicating prior eras.
        event_bus.subscribe(task_id, _cb)
        # Remove a stale callback if close or a newer attach won during subscription.
        with self._lock:
            stale = self._cbs.get(task_id) is not _cb
        if stale:
            event_bus.unsubscribe(task_id, _cb)

    def _on_event(self, task_id: str, event: Event) -> None:
        if event.get("type") == "llm_call":
            # The full model-call record is appended by log_event (#333); the
            # bus carries only a lightweight summary with the same type name.
            return
        with self._lock:
            fh = self._files.get(task_id)
            if fh is None:
                return
            self._write_locked(task_id, fh, event)

    def _write_locked(self, task_id: str, fh: Any, event: Dict[str, Any]) -> bool:
        """Append one JSON line; caller holds ``_lock``. A failure is counted
        and the first one is logged (see the #260 note below)."""
        try:
            line = json.dumps(event, ensure_ascii=False, default=str) + "\n"
            fh.write(line)
            fh.flush()
            return True
        except Exception:
            # The bus swallows subscriber errors: count losses and log only the
            # first traceback. Serialization is inside this guard too (#260).
            first = self.write_failures.get(task_id, 0) == 0
            self.write_failures[task_id] = self.write_failures.get(task_id, 0) + 1
            if first:
                logger.exception(
                    "trace write failed for %s; events are being lost from "
                    "this task's trace — close() will log the total",
                    task_id,
                )
            return False

    def log_event(self, task_id: str, event_type: str, data: Dict[str, Any]) -> bool:
        """Append one log-only event to an already-attached task trace.

        This is the same file handle / lifecycle as bus events (``trace_end``,
        delete cleanup), used by model-call records that must not be broadcast.
        A closed, deleted or never-attached task returns ``False`` and never
        recreates the directory or file (late writes stay late).
        """
        with self._lock:
            fh = self._files.get(task_id)
            if fh is None:
                return False
            event = {"type": event_type, "data": data, "ts": time.time()}
            return self._write_locked(task_id, fh, event)

    def close(self, task_id: str) -> None:
        """Write ``trace_end``, unsubscribe, and close the file handle.

        Best-effort cleanup preserves the loss summary and bus unsubscription (#260).
        """
        with self._lock:
            fh = self._files.pop(task_id, None)
            cb = self._cbs.pop(task_id, None)
            bus = self._buses.pop(task_id, None)
            if fh is not None:
                end_event: Event = {"type": "trace_end", "data": {}, "ts": time.time()}
                try:
                    fh.write(json.dumps(end_event, ensure_ascii=False, default=str) + "\n")
                    fh.flush()
                except OSError:
                    logger.exception(
                        "trace_end write failed for %s; the JSONL has no end marker",
                        task_id,
                    )
                try:
                    fh.close()
                except OSError:
                    logger.exception("trace file close failed for %s", task_id)
            # End-of-era loss summary complements the first per-event warning (#260).
            lost = self.write_failures.pop(task_id, 0)
            if lost:
                logger.error(
                    "trace for %s lost %d event(s) to write failures; the JSONL "
                    "is incomplete",
                    task_id,
                    lost,
                )
        # Always unsubscribe outside the lock, or a stale callback double-writes the next era (#213).
        if bus is not None and cb is not None:
            bus.unsubscribe(task_id, cb)

    def file_path(self, task_id: str) -> Path:
        """Absolute path of ``task_id``'s trace file (may not exist)."""
        return self._dir / f"{task_id}.jsonl"
