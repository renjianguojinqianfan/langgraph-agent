"""Task lifecycle orchestration.

Owns task creation, runs the LangGraph graph on a background thread, and
exposes stop / query APIs. The graph nodes publish events through the
:class:`EventBus`; task records persist through :class:`Persistence`. A
``stop_requested`` flag (checked at each node entry) guarantees the ≤2s
interrupt requirement (P0-9).
"""

from __future__ import annotations

import copy
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, cast

from langgraph.types import Durability

from ..api.schemas import (
    ChatTurn,
    StepRecord,
    SubTask,
    Task,
    TaskMode,
    TaskStatus,
)
from ..config import Settings
from ..core.agent.graph import build_graph
from ..core.agent.nodes import (
    STOP_REASON_STEP_BUDGET,
    STOP_REASON_USER_STOP,
    STOP_REASONS,
    AgentRuntime,
)
from ..core.agent.policy import DangerPolicy, warn_unmatched_rules
from ..core.agent.skill_injection import (
    SkillInjection,
    resolve_skill_injection,
    selected_skill_names,
)
from ..core.agent.state import AgentState, initial_agent_state
from ..core.agent.subagent import SubAgentExecutor
from ..core.capability_packages import (
    enabled_tool_names,
    injection_fragments,
    mcp_package_enabled,
    mounted_tool_names,
    package_for_tool,
    subagent_package_enabled,
    validate_packages,
)
from ..core.llm.client import LLMClient
from ..core.llm.factory import build_llm_client
from ..core.llm.openai_compat import create_llm_client
from ..core.llm.trace import redact_structure
from ..core.runtime_context import (
    get_current_task_id,
    normalize_workspace,
    reset_runtime_context,
    set_runtime_context,
    workspace_key,
)
from ..core.tools.base import BaseTool
from ..core.tools.registry import build_tools
from ..core.tools.shell import ShellTool
from ..core.tools.subagent_tool import SpawnSubagentTool
from ..utils.logging import get_logger
from . import plan_file
from .changes import ChangesRecorder, ChangesStore
from .event_bus import EventBus
from .model_store import IMPLEMENTED_PROTOCOLS, ModelStore, ResolvedModel
from .persistence import Persistence, PersistenceError
from .plugins_store import EffectivePluginsConfig, resolve_effective_plugins
from .runtime_settings import RuntimeSettingsSnapshot, RuntimeSettingsStore
from .trace import TraceRecorder

if TYPE_CHECKING:  # 只给类型检查器：运行期 McpClientManager 由 _load_mcp_tools 懒加载
    from ..core.mcp.client import McpClientManager

logger = get_logger("task_manager")

#: D-38: one step's reasoning is capped before it is persisted / sent over SSE.
REASONING_TRUNCATE_LIMIT = 8000

#: Settlement text for a call no live process will ever answer.
IN_FLIGHT_TOOL_CALL_TEXT = "interrupted before the tool call returned"

# langgraph 1.x durability mode — the one 1.x feature this migration adopts
# (Issue #7; selection rationale in docs/migration-langgraph-1x.md §5).
#
# "sync" completes the checkpoint write before the next superstep starts, which
# is exactly what the resume contract needs: stop() -> INTERRUPTED has to leave
# a snapshot on disk that a rebuilt process can continue from. The 1.x default
# ("async") hands the write to a background executor — that is the race the
# double-probe in _has_checkpoint() was written around — and "exit" writes
# nothing until the run ends, which would break stop-resume outright.
# Measured over 12 runs per mode: a node in superstep N+1 sees superstep N's
# checkpoint 12/12 under "sync", 0/12 under "async"/default, 0/12 under "exit".
_DURABILITY: Durability = "sync"

# Checkpoint store format stamp owned by this codebase (Issue #7 migration).
#
# langgraph's sqlite saver keeps no schema-version table of its own — 2.0.11
# and 3.1.1 run the very same ``CREATE TABLE IF NOT EXISTS`` script — so an
# upgraded stack cannot tell "written before the 0.2→1.2.x migration" from
# "written by it" without a marker we write ourselves. ``PRAGMA user_version``
# is an integer in the sqlite header that ``SqliteSaver`` never reads and never
# resets, which makes it the cheapest honest home. The A/B measurement behind
# this (3.1.1 *can* read 2.0.11 snapshots losslessly, and why we refuse anyway)
# is recorded in docs/migration-langgraph-1x.md §2.
#
# v2 = S5 (#139): planner/executor merged into one ``agent`` node. A v1
# snapshot was written by a different graph, so continuing its pregel schedule
# under this build is exactly the "never proven" case the stamp exists to
# refuse — the store is refused, not silently replayed.
CHECKPOINT_FORMAT_VERSION = 2

# Where the refusal message sends the operator.
_CHECKPOINT_FORMAT_DOC = "docs/migration-langgraph-1x.md"


def _count_store_rows(conn) -> int:
    """Rows across both checkpoint tables (either alone can pin a resume).

    ``writes`` holds the pending-task records a resumed superstep replays, so a
    store with only ``writes`` rows is not empty either. Table names come from a
    fixed literal tuple, never from input — one of the CVEs closed by 3.1.1 was
    exactly an injected filter key reaching SQL.
    """
    total = 0
    for table in ("checkpoints", "writes"):
        exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if exists:
            total += int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    return total


def _inspect_checkpoint_store(db_path: Path) -> tuple[bool, str, str]:
    """Decide whether an existing checkpoint sqlite file may be mounted.

    Returns ``(usable, kind, detail)``. ``kind`` is one of ``new`` / ``empty`` /
    ``stamped`` (usable) or ``legacy`` / ``older`` / ``newer`` / ``unreadable``
    (refused); the caller picks the operator-facing text from ``kind``, because
    "this predates the migration, move it away" and "this file is broken or
    locked, go
    fix the cause" call for opposite remediation.

    A store is usable only when it carries *exactly* this build's format stamp.
    An unstamped store with rows can only predate the migration, and a higher
    stamp means a newer build wrote it; either way resuming from it would bet
    the P3 contract on execution-position equivalence that was never proven
    (rationale + A/B measurement: docs/migration-langgraph-1x.md §2).

    Opened ``mode=ro`` on purpose: the last read-write connection to close on a
    WAL database makes sqlite fold ``-wal`` into the main file and drop the
    ``-wal`` / ``-shm`` sidecars — i.e. the mere act of *deciding to refuse*
    would rewrite the bytes an operator may still want to inspect with the old
    stack. Read-only also means no tables are ever created here.
    """
    if not db_path.exists():
        return True, "new", "no store yet"
    import sqlite3

    try:
        conn = sqlite3.connect(
            f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=10.0
        )
        try:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version == CHECKPOINT_FORMAT_VERSION:
                return True, "stamped", f"format v{version}"
            if version > CHECKPOINT_FORMAT_VERSION:
                return False, "newer", (
                    f"stamped format v{version} by a newer build (this build "
                    f"writes v{CHECKPOINT_FORMAT_VERSION})"
                )
            if version > 0:
                # Stamped by an older build of this codebase. Since #139 that is
                # a *different graph* (planner/executor → agent), so its schedule
                # is not something this build can vouch for either.
                return False, "older", (
                    f"stamped format v{version} by an older build (this build "
                    f"writes v{CHECKPOINT_FORMAT_VERSION})"
                )
            rows = _count_store_rows(conn)
            if rows == 0:
                return True, "empty", "no snapshots to corrupt"
            return False, "legacy", (
                f"{rows} pre-migration row(s) in checkpoints/writes, no format "
                f"stamp (this build writes v{CHECKPOINT_FORMAT_VERSION})"
            )
        finally:
            conn.close()
    except Exception as exc:  # corrupt / locked / not a sqlite file at all
        # Refuse rather than crash startup: an unreadable store must not take the
        # whole service down, and must not be mounted half-way either.
        return False, "unreadable", f"{type(exc).__name__}: {exc}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskManager:
    def __init__(
        self,
        settings: Settings,
        event_bus: EventBus,
        persistence: Persistence,
        llm_client: Optional[LLMClient] = None,
        tools: Optional[List[BaseTool]] = None,
        default_workspace: Optional[Path] = None,
        model_store: Optional[ModelStore] = None,
        llm_factory: Optional[Callable[[Any, str], LLMClient]] = None,
        packages: Optional[frozenset[str]] = None,
        plugins: Optional[EffectivePluginsConfig] = None,
    ) -> None:
        self.settings = settings
        self.event_bus = event_bus
        self.persistence = persistence
        #: Where a task without an explicit workspace runs. ``backend.main``
        #: passes the launch directory (ADR 0010); a directly constructed
        #: manager falls back to the historical sandbox root.
        self._default_workspace = normalize_workspace(
            default_workspace or settings.artifacts_path
        )
        # The model store comes first: #362c derives the effective context
        # budget from the current default model's window. The provider is a
        # callable, so later model edits are visible without a restart.
        self.models = model_store or ModelStore(settings)
        # #364b: one global runtime setting, read before any round/runtime is
        # built. A malformed file fails startup readably instead of resetting.
        self.runtime_settings = RuntimeSettingsStore(
            settings, model_window_provider=self.default_context_window
        )
        self._injected_llm = llm_client
        self._llm = llm_client or create_llm_client(settings)
        self._llm_factory = llm_factory
        self._llm_clients: Dict[str, LLMClient] = {}
        #: Keys a live/cached client may still hold after a rotation. Memory
        #: only: the point is redaction, not a second credentials store.
        self._known_secrets: set[str] = set()
        #: The (model entry id, client) a round is pinned to; subagents inherit it.
        self._round_models: Dict[str, tuple[str, LLMClient]] = {}
        #: #364b: the max_steps frozen at each parent round's start. Subagents
        #: spawned by that round inherit it even if the global setting changes.
        self._round_max_steps: Dict[str, int] = {}
        #: #362b: (effective context budget, source) frozen at each parent
        #: round's start; subagents inherit this pair, not the live store.
        self._round_context_budget: Dict[str, tuple[int, str]] = {}
        #: #362c: the model window that produced the frozen budget, inherited by
        #: subagents for event/marker warning context.
        self._round_context_windows: Dict[str, int | None] = {}
        #: #394: the context compression strategy frozen at each parent round's
        #: start; subagents inherit it, never the live store.
        self._round_compress_strategies: Dict[str, str] = {}
        # D-53/D-56 (#67): global capability-package combination, resolved once
        # at manager construction. Precedence: explicit `packages` (test seam) >
        # the runtime's resolved `plugins` config (file/CLI) > resolve from
        # settings here (direct constructions, P4-1 compatibility). An unknown
        # preset fails startup instead of mounting a half face.
        if packages is not None:
            self.packages = validate_packages(packages)
        elif plugins is not None:
            self.packages = plugins.packages
        else:
            self.packages = resolve_effective_plugins(settings).packages
        self.injection_fragments = injection_fragments(self.packages)
        enabled_names = enabled_tool_names(self.packages)
        if tools is None:
            # True close (D-55): disabled package tools are never instantiated.
            self._tools = build_tools(settings, names=enabled_names)
        else:
            # Test / embedding seam: drop tools owned by a disabled package but
            # keep unknown names (test doubles and dynamic MCP tools). This is a
            # trust boundary for callers that inject their own list: production
            # always passes tools=None and only the package manifest decides the
            # face. An injected unknown name is treated as deliberately mounted
            # by the embedding test, not as a way to widen the capability face.
            self._tools = [
                tool
                for tool in tools
                if (owner := package_for_tool(tool.name)) is None
                or owner in self.packages
            ]
        #: #343/#400: per-round write/edit/shell sidecars. One store per manager; tests can
        #: read it directly (the HTTP face goes through the routes). Built before
        #: the subagent executor so a spawned subtask records on the parent task
        #: and its triggering round (spec §5.1 attribution).
        self.changes = ChangesStore(settings)
        # D-56: the sub-agent face is derived from the package face (the legacy
        # subagent_enabled switch stays as an extra gate for existing configs).
        self._subagent_enabled = (
            subagent_package_enabled(self.packages) and settings.subagent_enabled
        )
        self._subagent = (
            SubAgentExecutor(self, settings, self.changes)
            if self._subagent_enabled
            else None
        )
        # P2 item 1: connect MCP servers and append their tools (startup once).
        self._mcp: Optional[McpClientManager] = None
        self._load_mcp_tools(settings)
        # Issue #56: the spawn tool rides the subagent package now; the legacy
        # switch only removes it from the face (no second mount path).
        if not self._subagent_enabled:
            self._tools = [t for t in self._tools if t.name != "spawn_subagent"]
        self._tool_schemas = [t.to_openai_schema() for t in self._tools]
        self._wire_injected_tools()
        # #308 M1: the actually assembled face. Built from the same pure helper
        # (/api/plugins reads this via Runtime.plugins), then intersected with
        # the tools really present, so legacy gates and dynamically mounted MCP
        # tools are reflected exactly.
        actual_names = {tool.name for tool in self._tools}
        static_enabled = enabled_tool_names(self.packages)
        mounted = mounted_tool_names(
            self.packages,
            subagent_enabled=self._subagent_enabled,
            # Anything actually mounted that the enabled packages do not already
            # declare must still be reported: dynamic MCP tools, and the edge
            # where a dynamic name collides with a disabled package's builtin
            # (e.g. an MCP tool called "write" while the files package is off).
            extra_names=(
                name for name in actual_names if name not in static_enabled
            ),
        )
        self.assembled_tool_names: frozenset[str] = frozenset(
            name for name in mounted if name in actual_names
        )
        # #145: dead rules never fire — the same silent-loss family as a broken
        # table, one rule wide. The mount face is stable at manager construction
        # (MCP appended, subagent switch applied), so check it once here;
        # rationale and the per-run false-positive argument live in
        # warn_unmatched_rules.
        warn_unmatched_rules(
            DangerPolicy.from_settings(settings).rules,
            [tool.name for tool in self._tools],
        )
        # P0 item 4: resident trace recorder (EventBus subscriber).
        self._trace: Optional[TraceRecorder] = TraceRecorder(settings) if settings.trace_enabled else None

        self._lock = threading.Lock()
        self._active_states: Dict[str, AgentState] = {}
        self._threads: Dict[str, threading.Thread] = {}
        # #260: set once shutdown() ran to completion, so a repeat call (test
        # teardown, a second lifespan exit) says "already complete" instead of
        # replaying the whole release sequence. Read via getattr in shutdown()
        # for the same half-constructed-manager reason the other attributes
        # there are.
        self._shutdown_complete = False
        # Issue #4: with a checkpointer mounted, langgraph hands nodes a
        # per-superstep COPY of the state, so mutating ``_active_states``
        # (legacy path) never reaches a running graph. This authoritative
        # flag is what nodes poll instead; cleared when the run finishes.
        # Sub-agent ids (Issue #71) enter the dict too and have no run
        # teardown to pop them — ``SubAgentExecutor._request_worker_stop``
        # clears those from the subtask future's done callback instead.
        self._stop_flags: Dict[str, bool] = {}
        # #139: a round-end "停下" is published by _finalize_terminal, while a
        # human stop publishes immediately from stop(). This set keeps the two
        # from announcing the same park twice (the event is identical by design:
        # ADR 0008 decision 5 — all stops look the same).
        self._interrupt_announced: set[str] = set()
        # Spec Issue #4 (D1/D2): durable checkpointer — one sqlite file per
        # settings identity (checkpoint_path), not per manager instance: the
        # resume contract requires a rebuilt TaskManager to see snapshots
        # written by its predecessor. Within one process, concurrent managers
        # on the same file rely on sqlite WAL locking.
        self._checkpointer: Any = None
        self._checkpoint_conn: Any = None
        #: Why the store is unavailable when mounting failed (#253 AC2). None
        #: means "not degraded": checkpointing is either mounted or switched off
        #: by settings. The resume/continue 409 quotes this so the remediation
        #: matches the startup log instead of pointing at a generic cause.
        self.checkpoint_degraded_reason: Optional[str] = None
        if settings.checkpoint_enabled:
            self._mount_checkpointer(settings)
        # Spec Issue #4 (D5): crash recovery reconciliation — a fresh process
        # owns no execution threads, so persisted RUNNING tasks are orphans.
        self._reconcile_orphans()
        # #343: sidecar lifecycle uses the same authority — task directories
        # no record owns are orphans, and a round cut off by the crash gets
        # its best-effort finalize before its files can drift further.
        self._reconcile_changes()

    def _reconcile_changes(self) -> None:
        tasks = self.persistence.list_all()
        removed = self.changes.reconcile({task.id for task in tasks})
        if removed:
            logger.warning("Removed %d orphan changes director(ies)", removed)
        for task in tasks:
            try:
                self.changes.finalize_task(task.id, Path(task.workspace))
            except Exception:  # per-task isolation; a missing workspace is fine
                logger.warning("changes finalize failed for %s", task.id, exc_info=True)

    def _mount_checkpointer(self, settings: Settings) -> None:
        """Mount the sqlite saver, or refuse a store this build cannot vouch for.

        Refusing leaves ``_checkpointer`` as ``None``: the service still starts
        and new tasks still run their FIRST round — but without a checkpointer
        there is nothing to resume or continue from, so ``resume`` and
        ``send_message`` answer 409 for every task (AGENTS.md「任务路由」: 两类
        409 拒绝不可放松) until the file is moved away. "New tasks are unaffected"
        is therefore false and must not be claimed. No automatic migration and
        no partial mount — a refused file is never written to, so moving it away
        is the whole remediation.
        """
        import sqlite3

        from langgraph.checkpoint.sqlite import SqliteSaver

        ckpt_dir = settings.checkpoint_path
        db_path = ckpt_dir / "checkpoints.sqlite"
        try:
            ckpt_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            message = (
                f"checkpoint directory {ckpt_dir} is unusable "
                f"({type(exc).__name__}: {exc}); fix the path (it must be a "
                "writable directory) — do NOT delete snapshots. Resume and "
                "continuation stay disabled until the directory is usable."
            )
            logger.error("%s", message)
            self.checkpoint_degraded_reason = message
            return
        usable, kind, detail = _inspect_checkpoint_store(db_path)
        if not usable:
            self.checkpoint_degraded_reason = self._log_refused_store(db_path, kind, detail)
            return
        try:
            conn = sqlite3.connect(
                str(db_path),
                check_same_thread=False,
                timeout=10.0,  # tolerate the predecessor's in-flight writes
            )
        except Exception as exc:
            message = (
                f"checkpoint store {db_path} could not be opened "
                f"({type(exc).__name__}: {exc}); check permissions / disk space / "
                "locks and restart — do NOT delete snapshots. Resume and "
                "continuation stay disabled until the store is usable."
            )
            logger.error("%s", message)
            self.checkpoint_degraded_reason = message
            return
        # Stamp before the saver writes anything, so a store created by this
        # version is never again mistaken for a pre-migration one. A failed
        # stamp must degrade to "not mounted": letting it escape would turn a
        # read-only / locked / full data dir into a FastAPI startup crash,
        # strictly worse than pre-migration behavior (the old constructor never
        # wrote, so a bad store only ever failed one task inside run()).
        try:
            conn.execute(f"PRAGMA user_version = {int(CHECKPOINT_FORMAT_VERSION)}")
            conn.commit()
        except Exception as exc:
            try:
                conn.close()
            except Exception:  # pragma: no cover - defensive
                pass
            message = (
                f"checkpoint store {db_path} is not writable "
                f"({type(exc).__name__}: {exc}); fix the cause (permissions / "
                "disk full / stale lock) — do NOT delete snapshots. Resume and "
                "continuation stay disabled for every task (new ones run one "
                "round, then cannot continue) until the store is writable."
            )
            logger.error("%s", message)
            self.checkpoint_degraded_reason = message
            return
        self._checkpoint_conn = conn
        self._checkpointer = SqliteSaver(conn)
        logger.info("Checkpoint store mounted: %s (%s)", db_path, detail)

    def _log_refused_store(self, db_path: Path, kind: str, detail: str) -> str:
        """Refusal text per cause — the causes need opposite remediation.

        A pre-migration (or newer-format) store is void by design: move it away.
        An unreadable one is a permissions / integrity / locking problem: moving
        or deleting it destroys good snapshots and fixes nothing. Returns the
        logged message so the caller can expose the same remediation in the
        resume/continue 409 (#253 AC2).
        """
        if kind == "unreadable":
            message = (
                f"checkpoint store {db_path} is unreadable ({detail}); refusing "
                "to mount. This is not a migration artifact — check permissions / "
                "integrity / locks rather than deleting snapshots. Resume and "
                "continuation stay disabled until it is readable; new tasks run "
                "one round but cannot be continued either."
            )
            logger.error("%s", message)
            return message
        message = (
            f"checkpoint store {db_path} refused: {detail}. Snapshots written "
            "under a different checkpoint format are void by design — reading "
            "them back may well work, but continuing that pregel schedule under "
            "this scheduler was never proven, and data/ is disposable runtime "
            "state. Resume and continuation stay disabled for EVERY task (new "
            "ones included) until the file is moved away — a new task runs its "
            "first round, then parks with no checkpoint to continue from. "
            f"Rationale and measurement: {_CHECKPOINT_FORMAT_DOC}."
        )
        logger.error("%s", message)
        return message

    def _save_task(self, task: Task, *, strict: bool) -> bool:
        """Persist via :class:`Persistence` and make a failed dump visible.

        Request paths pass ``strict=True`` so the API reports the failure;
        worker/teardown paths log and continue because raising there would turn
        a disk problem into an unhandled thread exception. Callers that mutate a
        record and need rollback on failure use :meth:`_mutate_task` instead of
        this method directly.
        """
        if self.persistence.save_task(task):
            return True
        message = (
            f"could not persist task {task.id} ({task.status.value}); "
            "tasks.json was left unchanged"
        )
        if strict:
            raise PersistenceError(message)
        logger.error(
            "%s; the in-memory record now diverges from disk and is reconciled "
            "from tasks.json on the next startup",
            message,
        )
        return False

    @staticmethod
    def _field_snapshot(task: Task, fields: tuple[str, ...]) -> Dict[str, Any]:
        """Shallow snapshot of ``fields`` (containers copied, values shared).

        Shallow is deliberate (#264): a deep copy of a task with hundreds of
        steps would make every mode switch pay for the whole record, while the
        call sites only touch flat fields and the conversation list.
        """
        snapshot: Dict[str, Any] = {}
        for name in fields:
            value = getattr(task, name)
            snapshot[name] = copy.copy(value) if isinstance(value, (list, dict, set)) else value
        return snapshot

    def _mutate_task(
        self,
        task: Task,
        *,
        changes: Dict[str, Any],
        strict: bool,
    ) -> bool:
        """Apply one in-memory change and persist it as a single transaction.

        :class:`Persistence` cannot roll back an in-place edit itself: the task
        objects it hands out are the live records, so its ``previous`` snapshot
        is the same object the caller already mutated. This seam owns that
        rollback — snapshot the declared fields (the keys of ``changes``), apply
        ``changes``, save; on a failed save restore the snapshot so memory and
        ``tasks.json`` agree again.

        ``strict=True`` (request paths) re-raises :class:`PersistenceError`.
        ``strict=False`` (worker paths) deliberately does not raise: on a failed
        save memory is restored to the last successfully persisted state
        (memory == disk), the failure is only logged and signalled by returning
        False, and the caller still publishes the events it intended to publish
        and keeps running. Inside such a disk-failure window an event can thus
        describe a transition the record does not carry; the next startup
        reconciles from tasks.json. This is the D-10 trade-off, not silent
        divergence.

        File side effects are outside this transaction: a caller that writes the
        plan file must restore it itself when the record save fails.
        """
        fields = tuple(changes)
        previous = self._field_snapshot(task, fields)
        try:
            for name in fields:
                setattr(task, name, changes[name])
            attempted_status = task.status.value
            if self.persistence.save_task(task):
                return True
        except Exception:
            for name, value in previous.items():
                setattr(task, name, value)
            raise
        for name, value in previous.items():
            setattr(task, name, value)
        message = (
            f"could not persist task {task.id} ({attempted_status}); "
            "tasks.json was left unchanged"
        )
        if strict:
            raise PersistenceError(message)
        logger.error("%s; continuing without a durable record", message)
        return False

    def _attach_trace(self, task_id: str, *, strict: bool) -> None:
        """Attach the trace recorder; a file error must not fake a live run."""
        if self._trace is None:
            return
        try:
            self._trace.attach(self.event_bus, task_id)
        except OSError as exc:
            if strict:
                raise RuntimeError(
                    f"trace is unavailable for task {task_id} "
                    f"({type(exc).__name__}: {exc}); fix the trace directory and retry"
                ) from exc
            logger.warning(
                "trace attach failed for %s (%s: %s); continuing without trace",
                task_id,
                type(exc).__name__,
                exc,
            )

    def _close_trace_quietly(self, task_id: str) -> None:
        if self._trace is None:
            return
        try:
            self._trace.close(task_id)
        except Exception:  # pragma: no cover - defensive cleanup
            logger.exception("trace cleanup failed for %s", task_id)

    def _reconcile_orphans(self) -> None:
        """Settle whatever a previous process left in flight.

        Runs exactly once per construction (the constructor), when no worker
        threads exist yet, so every in-flight step or call in tasks.json is by
        definition a dead process's leftover. RUNNING/PENDING tasks become
        INTERRUPTED (PENDING covers the crash window between create_task()
        persisting and the thread flipping the status to RUNNING); the cause
        is unknown so task stop_reason and the interrupted round's per-turn
        stop_reason stay empty (earlier rounds keep theirs); every
        record's in-flight steps are settled too — including INTERRUPTED
        records an older startup already flipped without touching their steps.
        Statuses outside RUNNING/PENDING are never rewritten.
        """
        settled: list[tuple[Task, bool, str, str]] = []
        for task in self.persistence.list_all():
            try:
                original_status = task.status.value
                was_live = task.status in (TaskStatus.RUNNING, TaskStatus.PENDING)
                candidate = task.model_copy(deep=True)
                changed = self._settle_in_flight_steps(candidate)
                if was_live:
                    candidate.status = TaskStatus.INTERRUPTED
                    candidate.stop_reason = ""
                    candidate.conversation = self._stamp_round_stop_reason(
                        candidate.conversation, ""
                    )
                    changed = True
                if not changed:
                    continue
                candidate.updated_at = _now()
                settled.append((candidate, was_live, original_status, task.id))
            except Exception:  # per-task isolation: one bad record can't stall the sweep
                logger.exception("Failed to reconcile orphan task %s", task.id)

        if not settled:
            return
        if not self.persistence.save_tasks([candidate for candidate, _, _, _ in settled]):
            logger.error(
                "Startup reconciliation could not persist %d record(s); "
                "tasks.json was left unchanged",
                len(settled),
            )
            return

        reconciled = 0
        for _, was_live, original_status, task_id in settled:
            if was_live:
                reconciled += 1
                logger.warning(
                    "Orphaned %s task %s reconciled to INTERRUPTED",
                    original_status,
                    task_id,
                )
            else:
                logger.warning(
                    "Settled in-flight steps on %s task %s",
                    original_status,
                    task_id,
                )
        if reconciled:
            logger.info("Startup reconciliation completed: %d task(s).", reconciled)

    def _settle_in_flight_steps(self, task: Task) -> bool:
        """Settle steps/calls no live process can finish; True when changed.

        Two callers write records whose in-flight state has no owner left:
        startup reconciliation (a dead process's leftovers) and
        ``_finalize_terminal`` (resume restores checkpoint steps verbatim and
        ``finish`` only settles the current round's last step, so the dead
        round's step would be re-persisted). Flipping the task status alone is
        not enough: without this a parked record keeps its round labelled
        执行中 forever. A step interrupted mid-flight is ``failed`` (its round
        never completed) and its pending calls become ``skipped``; already
        settled steps/calls are untouched.
        """
        changed = False
        for step in task.steps:
            if step.status == "running":
                step.status = "failed"
                changed = True
            for call in step.tool_calls:
                if call.status == "pending":
                    call.status = "skipped"
                    call.error = call.error or IN_FLIGHT_TOOL_CALL_TEXT
                    changed = True
        return changed

    # ── P1 wiring of runtime-injected tools ──
    def _wire_injected_tools(self) -> None:
        """Give stateful tools their service references (subagent, shell stop)."""
        for t in self._tools:
            if isinstance(t, SpawnSubagentTool):
                t.executor = self._subagent
            elif isinstance(t, ShellTool):
                # Nodes are synchronous: a stop clicked while a command is
                # running is only observable from inside the tool. The flag
                # stays authoritative (is_stop_flagged), and the run loop polls
                # this on the worker thread.
                t.stop_checker = self._current_task_stopped
            # McpTool holds its McpClientManager reference at construction time,
            # so it needs no wiring here.

    def _current_task_stopped(self) -> bool:
        """Whether the task bound to this worker thread has a stop request."""
        task_id = get_current_task_id()
        if not task_id:
            return False
        return self.is_stop_flagged(task_id)

    # ── P2 item 1: MCP client tool registration ──
    def _load_mcp_tools(self, settings: Settings) -> None:
        """Connect configured MCP servers and append their tools.

        ``_tools`` already contains the built-ins, so a name clash keeps the
        existing tool and logs a warning. A missing SDK or a failing server only
        logs a warning — startup always continues.
        """
        # D-56 (#67): the mcp capability package is a real off switch — even
        # with mcp_enabled=true, a disabled package must not connect or lazily
        # import the MCP client.
        if not mcp_package_enabled(self.packages):
            logger.info("mcp capability package disabled; skipping MCP tools.")
            return
        if not settings.mcp_enabled:
            logger.info("mcp_enabled=false; skipping MCP tools.")
            return
        from ..core.mcp.client import McpClientManager
        from ..core.tools.mcp_tool import McpTool

        manager = McpClientManager(settings)
        self._mcp = manager
        try:
            discovered = manager.connect_all()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("MCP connect_all failed: %s", exc)
            return
        if not discovered:
            return
        existing = {t.name for t in self._tools}
        added = 0
        for item in discovered:
            name = item.get("name", "")
            if not name:
                continue
            tool = McpTool(
                server_name=item.get("server", ""),
                tool_name=name,
                description=item.get("description", ""),
                input_schema=item.get("input_schema") or {},
                manager=manager,
                settings=settings,
            )
            if tool.name in existing:
                logger.warning(
                    "MCP tool %r conflicts with an existing tool; keeping the existing one.",
                    tool.name,
                )
                continue
            self._tools.append(tool)
            existing.add(tool.name)
            added += 1
        if added:
            logger.info("Registered %d MCP tool(s).", added)

    # ── P2 item 1: graceful shutdown ──
    @staticmethod
    def _release_step(label: str, action: Callable[[], None]) -> bool:
        """Run one shutdown step under one log discipline (#260).

        Success logs ``shutdown: <label> done``; a failure logs a warning and
        returns False, so the caller's final line can tell "complete" from
        "finished with errors" without every step repeating the
        try/except/else shape.
        """
        try:
            action()
        except Exception as exc:
            logger.warning("shutdown: %s failed: %s", label, exc)
            return False
        logger.info("shutdown: %s done", label)
        return True

    def wait_for_idle(self, timeout: float = 5.0) -> bool:
        """Wait up to ``timeout`` for every task worker to finish.

        True means no worker thread is still alive (the caller's own thread is
        never counted). Used by the shared-backend stop path (#332): tasks are
        asked to stop first, then the control plane waits here before the
        terminal records and the checkpoint connection are touched.
        """
        deadline = time.monotonic() + max(0.0, timeout)
        current = threading.current_thread()
        while True:
            alive = [
                th
                for th in list(getattr(self, "_threads", {}).values())
                if th is not current and th.is_alive()
            ]
            if not alive:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            for th in alive:
                th.join(timeout=remaining)

    def shutdown(self) -> bool:
        """Release process-level resources (MCP child processes).

        Returns True when every resource was released (including a repeat call
        after a clean shutdown); False when a worker outlived the join or a
        release step failed — the same condition the "incomplete" /
        "finished with errors" log lines name. Callers that only log ignore the
        value; the stop endpoint (#332) uses it to avoid reporting a partial
        shutdown as complete.

        Idempotent: calling it multiple times, or constructing a new
        :class:`TaskManager` over an old one, never leaks connections.

        #260: every step logs. A shutdown that hung on a worker or skipped a
        resource used to leave no trace at all in the log; the operator now
        sees begin → MCP cleanup → worker join → store close → done, and a
        warning names whatever did not complete. A repeat call after a fully
        released shutdown says "already complete" instead of replaying the
        whole sequence (which read as if resources were released a second
        time); a shutdown that ended in errors leaves the latch open so the
        next call retries the steps.
        """
        if getattr(self, "_shutdown_complete", False):
            logger.info("shutdown: already complete; nothing to release")
            return True
        logger.info("shutdown: begin")
        failed = False
        mcp = getattr(self, "_mcp", None)
        if mcp is not None:
            failed = not self._release_step("MCP cleanup", mcp.cleanup)
            self._mcp = None
        # Let in-flight workers finish committing their checkpoints BEFORE the
        # sqlite connection goes away — closing under a writing thread is what
        # corrupted the shared WAL file and crashed native sqlite3.
        alive = 0
        for th in list(getattr(self, "_threads", {}).values()):
            if th is not threading.current_thread() and th.is_alive():
                th.join(timeout=5.0)
                if th.is_alive():
                    alive += 1
        # Credential hygiene is independent of the DB: this must run even when
        # a worker outlived the join (early return below) or no store was ever
        # mounted, otherwise an early return silently keeps API keys in memory.
        # c5 trade-off (kept explicit): ``_round_models`` is cleared
        # unconditionally here (a side effect of R3), so a worker that outlives
        # shutdown can no longer hand the parent round's model to a subagent and
        # re-resolves it. The window is process exit only, and keeping
        # ``_known_secrets`` unconditional too is the safer half of the pair.
        # N3: this lock is held for the in-memory clears above only — every
        # critical section is short and at most one tasks.json write happens
        # later; a timed acquire would add failure modes for no measured gain.
        with self._lock:
            self._known_secrets.clear()
            self._round_models.clear()
        if alive:
            # Terminal line for this path: the warning names the condition and
            # its consequence, and the next shutdown() retries the join — the
            # flag below stays unset precisely so that retry can still close
            # the connection.
            logger.warning(
                "shutdown: incomplete — %d worker thread(s) still alive after "
                "5s; leaving the checkpoint connection open so they can finish "
                "writing. Process exit will close it.",
                alive,
            )
            return False
        logger.info("shutdown: all worker threads joined")
        conn = getattr(self, "_checkpoint_conn", None)
        if conn is not None:
            failed = not self._release_step("checkpoint connection close", conn.close) or failed
            self._checkpointer = None
            self._checkpoint_conn = None
        # "complete" is a claim about every step: a warning above must not be
        # followed by a success line that contradicts it.
        if failed:
            logger.warning("shutdown: finished with errors (see the warnings above)")
            # The latch stays OPEN on purpose (#260 rework): a failed step is
            # often transient (a locked store closes on the next try), and
            # latching here would turn every later call into a silent no-op
            # that claims "already complete".
            return False
        logger.info("shutdown: complete")
        self._shutdown_complete = True
        return True

    # ── creation / query ──
    @staticmethod
    def _require_workspace(task: Task) -> None:
        if not Path(task.workspace).is_dir():
            raise RuntimeError(f"task workspace no longer exists: {task.workspace}")

    def _build_llm(self, model: ResolvedModel, key: str) -> LLMClient:
        """Build one client for a resolved model, dispatching on protocol.

        D-35: ``openai-compatible`` and ``anthropic`` both go through the one
        factory; the D-36 params resolved by ``ModelStore`` (entry overrides
        provider) ride along. A test-injected factory still wins over both.
        """
        if key:
            self._known_secrets.add(key)
        if model.protocol not in IMPLEMENTED_PROTOCOLS:
            raise RuntimeError(f"model protocol {model.protocol!r} is not supported")
        if self._llm_factory is not None:
            return self._llm_factory(model, key)
        return build_llm_client(
            protocol=model.protocol,
            base_url=model.base_url,
            model=model.model,
            key=key,
            timeout=self.settings.llm_request_timeout_sec,
            temperature=model.temperature,
            max_tokens=model.max_tokens,
            thinking=model.thinking,
            reasoning_effort=model.reasoning_effort,
        )

    def _llm_for(self, task: Optional[Task]) -> LLMClient:
        """The task's model client, cached per model entry (ADR 0010 decision 7)."""
        if self._injected_llm is not None:
            return self._injected_llm
        if self.settings.use_mock_llm:
            return self._llm
        requested = task.model if task is not None else ""
        # Resolve, read the key, check the cache and build under one lock: a
        # concurrent provider/model edit invalidates the cache before this
        # method can insert a client built from the pre-edit resolution.
        with self._lock:
            model = self.models.resolve(requested)
            if model is None:
                # A pinned model that no longer exists must not silently
                # reroute the conversation to another provider.
                raise RuntimeError(
                    f"model {requested!r} no longer exists; switch the task's model"
                )
            client = self._llm_clients.get(model.id)
            if client is None:
                client = self._build_llm(model, self.models.key_for(model.id))
                self._llm_clients[model.id] = client
        return client

    def _pin_round_model(self, task: Task) -> LLMClient:
        """Fix this round's client; a subagent must not re-read the task record."""
        llm = self._llm_for(task)
        model_id = self.model_id_for(task)
        with self._lock:
            self._round_models[task.id] = (model_id, llm)
        return llm

    def round_llm_for(self, task_id: str) -> Optional[tuple[str, LLMClient]]:
        with self._lock:
            return self._round_models.get(task_id)

    def llm_for_task_id(self, task_id: str) -> LLMClient:
        return self._llm_for(self.persistence.load_task(task_id))

    def model_id_for(self, task: Optional[Task]) -> str:
        """The model entry id a task runs with; empty task -> the global default."""
        return (task.model if task is not None else "") or self.models.default_id

    def context_window_for(self, model_id: Optional[str]) -> int | None:
        """The entry's optional real context window (#376 / 362a).

        Unknown / deleted entries return ``None`` instead of inventing a
        window; the derivation then falls back to env / default.
        """
        entry = self.models.get_model(model_id or self.models.default_id)
        return entry.context_window if entry is not None else None

    def default_context_window(self) -> int | None:
        """The window of the global default model (settings GET / store reads)."""
        return self.context_window_for(None)

    def redact(self, text: str) -> str:
        """Strip every known key from text before it is logged, stored or sent."""
        secrets = set(self._known_secrets) | self.models.secret_values()
        for secret in secrets:
            if secret:
                text = text.replace(secret, "[redacted]")
        return text

    def trace_sink(
        self, task_id: str
    ) -> Optional[Callable[[str, Dict[str, Any]], bool]]:
        """Append a log-only model-call record to this task's existing trace.

        Returns ``None`` when tracing is off; a closed/deleted task makes the
        callable return ``False`` instead of recreating the file (#333).
        """
        if self._trace is None:
            return None
        recorder = self._trace

        def _sink(event_type: str, data: Dict[str, Any]) -> bool:
            return recorder.log_event(task_id, event_type, data)

        return _sink

    def publish_llm_call(self, task_id: str, payload: Dict[str, Any]) -> None:
        """SSE carries only this lightweight model-call summary (#333)."""
        self.event_bus.publish(task_id, "llm_call", payload)

    def redact_reasoning(self, text: str) -> str:
        """D-38: the copy of a step's reasoning that may leave the graph.

        Redact first (a reasoning trace can quote a tool input / key), then
        truncate by character count. The raw trace in `state.messages` is
        untouched — the next protocol turn may need it verbatim.
        """
        cleaned = self.redact(str(text or ""))
        return cleaned[:REASONING_TRUNCATE_LIMIT]

    def reasoning_scope_for(self, model_id: Optional[str]) -> str:
        """D-39 compatibility identity of the model that produced a turn.

        Assistant reasoning is replayable only inside the same provider and
        protocol: DeepSeek-style thinking endpoints require their own trace
        back, and Anthropic uses a different block shape. The graph tags
        assistant messages with this string and strips foreign reasoning when
        building a request. Unknown model -> empty (tests / legacy fakes keep
        history untouched).
        """
        entry = self.models.get_model(model_id or "")
        if entry is None:
            return ""
        provider = self.models.get_provider(entry.provider_id)
        if provider is None:  # pragma: no cover - load() drops orphan entries
            return ""
        return f"{provider.id}:{provider.protocol}"

    def set_model(self, task_id: str, model_id: str) -> Dict[str, Any]:
        """Switch a task's model; the next message uses it."""
        if self.models.get_model(model_id) is None:
            raise RuntimeError(f"unknown model {model_id!r}")
        with self._lock:
            task = self.persistence.load_task(task_id)
            if task is None:
                raise RuntimeError(f"task {task_id} not found")
            self._mutate_task(
                task,
                changes={"model": model_id, "updated_at": _now()},
                strict=True,
            )
            return {
                "ok": True,
                "model": model_id,
                "task": task.model_dump(mode="json"),
            }

    def set_task_model(
        self, task_id: str, *, provider: str, model: str
    ) -> Dict[str, Any]:
        """Switch a task to \u0060{provider, model}\u0060; the entry is created on demand.

        D-34: a raw model id outside the catalog stays usable and becomes a
        ``source: manual`` entry; switching to the same pair twice reuses it.
        """
        with self._lock:
            if self.models.get_provider(provider) is None:
                raise KeyError(provider)
            task = self.persistence.load_task(task_id)
            if task is None:
                raise RuntimeError(f"task {task_id} not found")
            entry = self.models.ensure_model_entry(provider, model)
            self._mutate_task(
                task,
                changes={"model": entry.id, "updated_at": _now()},
                strict=True,
            )
            self._llm_clients.pop(entry.id, None)
            return {
                "ok": True,
                "model": entry.id,
                "task": task.model_dump(mode="json"),
            }

    def set_default_model(self, model_id: str) -> None:
        with self._lock:
            self.models.set_default(model_id)

    # Provider / catalog mutations (D-34): model mutations go through the
    # manager so the client cache cannot keep serving an old address / key. A
    # provider edit or a key rotation can affect every model entry under that
    # provider, so the whole cache is dropped (clients are cheap to rebuild; a
    # stale credential is not).
    def add_provider(self, **fields: Any) -> Dict[str, Any]:
        with self._lock:
            provider = self.models.add_provider(**fields)
            return self.models.provider_public(provider.id)

    def update_provider(self, provider_id: str, **fields: Any) -> Dict[str, Any]:
        with self._lock:
            old_key = self.models.provider_key_for(provider_id)
            provider = self.models.update_provider(provider_id, **fields)
            self._llm_clients.clear()
            if old_key:
                self._known_secrets.add(old_key)
            return self.models.provider_public(provider.id)

    def delete_provider(self, provider_id: str) -> None:
        with self._lock:
            old_key = self.models.provider_key_for(provider_id)
            self.models.delete_provider(provider_id)
            self._llm_clients.clear()
            if old_key:
                self._known_secrets.add(old_key)

    def add_model_entry(
        self,
        provider_id: str,
        *,
        model: str,
        name: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        thinking: Optional[bool] = None,
        reasoning_effort: Optional[str] = None,
        context_window: Optional[int] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            entry = self.models.add_model(
                provider_id,
                model=model,
                name=name,
                temperature=temperature,
                max_tokens=max_tokens,
                thinking=thinking,
                reasoning_effort=reasoning_effort,
                context_window=context_window,
            )
            return self.models.model_public(entry.id)

    def update_model_entry(self, provider_id: str, model_id: str, **fields: Any) -> Dict[str, Any]:
        with self._lock:
            entry = self.models.update_model(provider_id, model_id, **fields)
            # The entry's D-36 params feed the request construction, so a cached
            # client for it is stale; providers are few, rebuild is cheap.
            self._llm_clients.clear()
            return self.models.model_public(entry.id)

    def delete_model_entry(self, provider_id: str, model_id: str) -> None:
        with self._lock:
            self.models.delete_model(provider_id, model_id)
            self._llm_clients.pop(model_id, None)

    def test_model(self, model_id: str) -> Dict[str, Any]:
        """Send one minimal request; the key never appears in the answer."""
        model = self.models.resolve(model_id)
        if model is None:
            raise KeyError(model_id)
        if self.settings.use_mock_llm:
            return {"ok": True, "note": "mock mode"}
        key = self.models.key_for(model.id)
        if not key:
            return {"ok": False, "error": "key not set"}
        try:
            # #351: probes are not part of a conversation, but OpenCode still
            # requires a session; a fresh temporary id is never reused.
            self._build_llm(model, key).complete(
                [{"role": "user", "content": "ping"}],
                max_tokens=1,
                session_id=uuid.uuid4().hex,
            )
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": self.redact(str(exc))}

    @staticmethod
    def _seed_plan(task: Task) -> Dict[str, Any]:
        """Plan state from the file, bumping the version when it changed."""
        text = plan_file.read_plan(Path(task.workspace), task.id)
        digest = plan_file.plan_hash(text)
        version = task.plan_version
        if digest != task.plan_hash and text.strip():
            version += 1
        return {
            "plan_text": text,
            "plan_version": version,
            "plan_hash": digest,
        }

    def _seed_plan_lenient(self, task: Task) -> Optional[Dict[str, Any]]:
        """``_seed_plan`` that degrades to "keep what the round has" (#260).

        A transient lock (Windows AV scanner, an editor holding the file) must
        not fail a round that is already running: the worker threads seed the
        plan over the checkpoint and would otherwise mark the whole task
        FAILED — the reviewer's MEDIUM-2. Returns ``None`` when the OS refused
        the read, and the caller keeps the restored state's plan untouched
        (for a fresh ``run()``, an empty plan) plus a warning.

        Only :class:`~backend.services.plan_file.PlanIOError` is absorbed: a
        decode error (persistent content corruption) still fails the round, so
        a corrupt plan can never be silently ignored. The request-path
        pre-checks (``resume`` / ``_continue``) stay strict for both — a
        persistent failure must refuse with 409 before the record flips
        (#279 AC3), and a transient one is a retryable refusal.
        """
        try:
            return self._seed_plan(task)
        except plan_file.PlanIOError as exc:
            logger.warning(
                "plan seed failed for %s (%s); keeping the round's current plan",
                task.id,
                exc,
            )
            return None

    def create_task(
        self,
        title: Optional[str],
        user_input: str,
        mode: str = TaskMode.BUILD.value,
        workspace: Optional[str] = None,
        model: Optional[str] = None,
        skills: Optional[List[str]] = None,
    ) -> str:
        """Start one task (ADR 0008 decision 1: one task = one conversation).

        ``mode`` is the sticky task switch; default is build (decision 3).
        ``workspace`` is the page-supplied directory; absent -> the launch dir.
        ``model`` is a model entry id; absent -> the global default.
        """
        chosen = normalize_workspace(workspace or self._default_workspace)
        if not Path(chosen).is_dir():
            raise ValueError(f"workspace does not exist: {chosen}")
        model_id = model or self.models.default_id
        if self.models.get_model(model_id) is None:
            raise ValueError(f"unknown model: {model_id}")
        injection = self._resolve_skill_injection(skills or [], Path(chosen))
        task_id = uuid.uuid4().hex
        now = _now()
        task = Task(
            id=task_id,
            title=(title or user_input[:40]).strip(),
            user_input=user_input,
            workspace=chosen,
            model=model_id,
            status=TaskStatus.PENDING,
            mode=TaskMode(mode),
            conversation=[ChatTurn(
                role="user", content=user_input,
                skills=selected_skill_names(skills or []) if injection and injection.content else [],
            )],
            created_at=now,
            updated_at=now,
        )
        # Persist before attaching the trace: a failed dump must abort creation
        # (no worker, no trace file, no in-memory ghost). The trace itself is
        # observability, so a file error degrades instead of blocking the task.
        self._save_task(task, strict=True)
        self._attach_trace(task_id, strict=False)
        self.event_bus.publish(
            task_id,
            "task_created",
            {
                "task_id": task_id,
                "title": task.title,
                "status": task.status.value,
                **self._task_event_revision(task, round_no=1, step=0),
            },
        )
        if injection is not None:
            self._start_run(task_id, injection)
        else:
            self._start_run(task_id)
        return task_id

    def _resolve_skill_injection(
        self, names: List[str], workspace: Path
    ) -> Optional[SkillInjection]:
        """Resolve at send time; a disabled skills package ignores the field."""
        if "skills" not in self.packages or not names:
            return None
        injection = resolve_skill_injection(names, Path.home(), workspace)
        return injection if injection.content else None

    @property
    def default_workspace(self) -> str:
        """Directory a task without an explicit workspace runs in (#345)."""
        return self._default_workspace

    def save_runtime_settings(
        self,
        *,
        max_steps: int | None = None,
        context_token_budget_override: int | None = None,
        override_provided: bool = False,
        context_compress_strategy: str | None = None,
        strategy_provided: bool = False,
    ) -> RuntimeSettingsSnapshot:
        """Persist + cache a partial runtime-settings update.

        ``max_steps=None`` keeps the stored value; ``override_provided=False``
        keeps the stored override. Only an explicit override null clears it.
        ``strategy_provided=False`` keeps the stored strategy (#394).
        """
        return self.runtime_settings.save(
            max_steps,
            context_token_budget_override=context_token_budget_override,
            override_provided=override_provided,
            context_compress_strategy=context_compress_strategy,
            strategy_provided=strategy_provided,
        )

    def save_runtime_max_steps(self, max_steps: int) -> RuntimeSettingsSnapshot:
        """#364b compatibility wrapper; the next round reads the value."""
        return self.save_runtime_settings(max_steps=max_steps)

    def round_max_steps_for(self, task_id: str) -> int:
        """The value frozen when ``task_id``'s current round was built.

        A task that has never built a round has no snapshot and reads the
        current effective value (direct/unit calls). Production parent rounds
        write the map in ``_build_runtime`` before any tool can spawn.
        """
        with self._lock:
            return self._round_max_steps.get(
                task_id, self.runtime_settings.max_steps
            )

    def round_context_budget_for(self, task_id: str) -> tuple[int, str]:
        """#362b: the (budget, source) frozen at the parent round's start."""
        snapshot = self.runtime_settings.snapshot()
        with self._lock:
            return self._round_context_budget.get(
                task_id,
                (
                    snapshot.context_token_budget,
                    snapshot.context_token_budget_source,
                ),
            )

    def round_context_window_for(self, task_id: str) -> int | None:
        """#362c: the model window frozen with the parent round's budget."""
        with self._lock:
            if task_id in self._round_context_windows:
                return self._round_context_windows[task_id]
        task = self.persistence.load_task(task_id)
        return self.context_window_for(self.model_id_for(task))

    def round_context_compress_strategy_for(self, task_id: str) -> str:
        """#394: the compression strategy frozen at the parent round's start."""
        with self._lock:
            frozen = self._round_compress_strategies.get(task_id)
        if frozen is not None:
            return frozen
        return self.runtime_settings.snapshot().context_compress_strategy

    def get_task(self, task_id: str) -> Optional[Task]:
        return self.persistence.load_task(task_id)

    def list_tasks(self, limit: int = 50, workspace: Optional[str] = None) -> List[Task]:
        target = normalize_workspace(workspace) if workspace else self._default_workspace
        return self.persistence.list_tasks(limit, workspace=target)

    def list_all_tasks(self, limit: int = 50) -> List[Task]:
        return self.persistence.list_tasks(limit)

    # ── delete history (#241) ──
    def _task_is_live(self, task_id: str, task: Task) -> bool:
        """Status alone is not enough: stop() flips the record while unwinding."""
        if task.status in (TaskStatus.PENDING, TaskStatus.RUNNING):
            return True
        thread = self._threads.get(task_id)
        return thread is not None and thread.is_alive()

    def delete_task(self, task_id: str) -> Dict[str, Any]:
        """Delete one task's history; never touches the workspace files.

        The live check and the record removal share ``self._lock`` with the
        resume()/continue() claim: a concurrent continuation either wins the
        lock first (we then see RUNNING and 409) or losses it and re-loads a
        missing record (it 409s). The worker can therefore never start after
        the record is gone and "resurrect" a deleted task.
        """
        with self._lock:
            task = self.persistence.load_task(task_id)
            if task is None:
                raise KeyError(task_id)
            if self._task_is_live(task_id, task):
                raise RuntimeError(f"task {task_id} is still running; stop it first")
            # Remove the record before any irreversible cleanup: the UI is
            # consistent as soon as this returns, and the loser of a claim race
            # can no longer find a task to start.
            self.persistence.delete_task(task_id)
        cleanup = self._cleanup_task_artifacts(task_id)
        return {"ok": True, "cleanup": cleanup}

    def delete_workspace_tasks(self, workspace: str) -> int:
        """Delete every task record under one workspace; disk files stay."""
        target = workspace_key(workspace)
        with self._lock:
            tasks = [
                task
                for task in self.persistence.list_all()
                if workspace_key(task.workspace) == target
            ]
            live = [task.id for task in tasks if self._task_is_live(task.id, task)]
            if live:
                raise RuntimeError(
                    f"{len(live)} task(s) in {workspace} are still running; stop them first"
                )
            deleted = self.persistence.delete_tasks([task.id for task in tasks])
        for task in tasks:
            self._cleanup_task_artifacts(task.id)
        return deleted

    def _cleanup_task_artifacts(self, task_id: str) -> Dict[str, bool]:
        """Best-effort checkpoint/trace removal; the record is the source of truth.

        The trace recorder is closed before the unlink: on Windows an open JSONL
        handle makes unlink fail, and the worker teardown pops ``_threads``
        *before* closing the trace, so a delete in that window used to leave the
        file behind with no retry. ``TraceRecorder.close`` is idempotent.
        """
        self.kill_background(task_id)
        checkpoint_removed = False
        if self._checkpointer is not None:
            try:
                self._checkpointer.delete_thread(task_id)
                checkpoint_removed = True
            except Exception:
                logger.exception("checkpoint cleanup failed for %s", task_id)
        trace_removed = False
        if self._trace is not None:
            try:
                self._trace.close(task_id)
            except OSError:
                logger.warning("trace close failed for %s", task_id, exc_info=True)
            try:
                self._trace.file_path(task_id).unlink(missing_ok=True)
                trace_removed = True
            except OSError:
                logger.warning("trace cleanup failed for %s", task_id, exc_info=True)
        self.event_bus.drop(task_id)
        with self._lock:
            self._active_states.pop(task_id, None)
            self._stop_flags.pop(task_id, None)
            self._round_models.pop(task_id, None)
            self._round_max_steps.pop(task_id, None)
            self._round_context_budget.pop(task_id, None)
            self._round_context_windows.pop(task_id, None)
            self._round_compress_strategies.pop(task_id, None)
            self._interrupt_announced.discard(task_id)
            self._threads.pop(task_id, None)
        changes_removed = self.changes.cleanup_task(task_id)
        return {
            "checkpoint": checkpoint_removed,
            "trace": trace_removed,
            "changes": changes_removed,
        }

    # ── run loop ──
    def _start_run(self, task_id: str, injection: Optional[SkillInjection] = None) -> None:
        t = threading.Thread(target=self.run, args=(task_id, injection), daemon=True)
        self._threads[task_id] = t
        t.start()

    def run(self, task_id: str, injection: Optional[SkillInjection] = None) -> None:
        """One round for a freshly created task (#330 shared core)."""
        self._execute_round(
            task_id,
            lambda graph, task: self._prepare_new_round(task, injection),
            entry="run",
            require_running=False,
            flip_running=True,
        )

    def _execute_round(
        self,
        task_id: str,
        prepare: Callable[[Any, Task], AgentState],
        *,
        entry: str,
        require_running: bool,
        flip_running: bool,
    ) -> None:
        """Assemble once, invoke once, settle once — the one round runner.

        New / resumed / continued rounds differ only in *admission* (request
        side) and in how the starting state is prepared; everything from
        runtime assembly to the ``finally`` teardown lives here so the three
        paths cannot drift apart (#330).

        ``prepare`` runs inside the try, after the runtime context is seated
        and the record is optionally flipped to RUNNING: a checkpoint restore
        needs the compiled graph, and a failure there must still settle the
        record and tear down this worker's references.
        """
        # P1-B / ADR 0010: this worker thread is bound to the task and its
        # workspace; tools read both from the runtime context.
        tokens: Optional[Any] = None
        try:
            current = self.persistence.load_task(task_id)
            if current is None:
                logger.warning("%s: unknown task %s", entry, task_id)
                return
            if require_running and current.status != TaskStatus.RUNNING:
                # A stop() (or a newer state) won the race before this worker
                # got here; yield to it rather than run a round it refused.
                logger.info(
                    "%s of %s superseded by newer state; aborting.",
                    entry.capitalize(),
                    task_id,
                )
                return
            tokens = set_runtime_context(task_id, Path(current.workspace))
            if flip_running:
                # Flip only now that this worker owns the task: the context is
                # seated first, so a failure here cannot leak a contextvar set.
                self._mutate_task(
                    current,
                    changes={"status": TaskStatus.RUNNING, "updated_at": _now()},
                    strict=False,
                )
            graph = build_graph(
                self._build_runtime(current), checkpointer=self._checkpointer
            )
            state = prepare(graph, current)
            self._active_states[task_id] = state

            final = graph.invoke(
                state, self._thread_config(task_id), **self._invoke_kwargs()
            )

            task = self.persistence.load_task(task_id)
            if task is None:
                raise RuntimeError(f"task {task_id} vanished during {entry}")
            self._finalize_terminal(task, final)
        except Exception as exc:  # pragma: no cover - defensive
            message = self.redact(str(exc))
            logger.error("%s crashed for task %s: %s", entry, task_id, message)
            task = self.persistence.load_task(task_id)
            active = self._active_states.get(task_id)
            active_round = int(active.get("round_no", 0) or 0) if active else 0
            active_step = (int(active.get("step_index", 0) or 0) or None) if active else None
            if task is not None:
                # #343: the round died here; settle its sidecars best-effort
                # before publishing so sidecar IO never sits between the
                # status becoming visible and its event (#402).
                try:
                    self.changes.finalize_round(
                        task.id,
                        active_round or self._round_number(task),
                        Path(task.workspace),
                    )
                except Exception:
                    logger.warning(
                        "changes finalize failed after crash for %s", task.id, exc_info=True
                    )
            # #402: same contract as _finalize_terminal — publish task_failed
            # BEFORE persisting FAILED so a poller of get_task() never sees the
            # terminal status ahead of its event. Payload revision fields only
            # read task.steps / task.plan_version, untouched by _mutate_task.
            self.event_bus.publish(
                task_id,
                "task_failed",
                {
                    "task_id": task_id,
                    "error": message,
                    **self._task_event_revision(
                        task,
                        round_no=active_round or None,
                        step=active_step,
                    ),
                },
            )
            if task is not None:
                self._mutate_task(
                    task,
                    changes={
                        "status": TaskStatus.FAILED,
                        "error": message,
                        # #395 rework: FAILED / unknown has no structured cause;
                        # clear any stale per-turn label on the current round.
                        "conversation": self._stamp_round_stop_reason(
                            list(task.conversation), ""
                        ),
                        "updated_at": _now(),
                    },
                    strict=False,
                )
        finally:
            self._active_states.pop(task_id, None)
            self._threads.pop(task_id, None)
            self._stop_flags.pop(task_id, None)
            self._round_models.pop(task_id, None)
            self._interrupt_announced.discard(task_id)
            if tokens is not None:
                reset_runtime_context(tokens)
            # P0 item 4: always close the trace (success / failure / interrupt /
            # superseded) so the JSONL terminates with a trace_end line.
            if self._trace is not None:
                self._trace.close(task_id)

    def _build_runtime(self, task: Task) -> AgentRuntime:
        """The per-round runtime; the three entries share this assembly."""
        model_id = self.model_id_for(task)
        context_window = self.context_window_for(model_id)
        snapshot = self.runtime_settings.snapshot_for_window(context_window)
        max_steps = snapshot.max_steps
        context_budget = snapshot.context_token_budget
        context_budget_source = snapshot.context_token_budget_source
        context_compress_strategy = snapshot.context_compress_strategy
        # Freeze the round values before a tool can spawn; a mid-round global
        # save or model-window edit must not leak into a later-spawned subagent.
        with self._lock:
            self._round_max_steps[task.id] = max_steps
            self._round_context_budget[task.id] = (
                context_budget,
                context_budget_source,
            )
            self._round_context_windows[task.id] = context_window
            self._round_compress_strategies[task.id] = context_compress_strategy
        return AgentRuntime(
            task_id=task.id,
            task_manager=self,
            llm=self._pin_round_model(task),
            tools=self._tools,
            tool_schemas=self._tool_schemas,
            max_steps=max_steps,
            context_budget=context_budget,
            context_budget_source=context_budget_source,
            context_window=context_window,
            context_compress_strategy=context_compress_strategy,
            model_profile=model_id,
            reasoning_scope=self.reasoning_scope_for(model_id),
            packages=self.packages,
            injection_fragments=self.injection_fragments,
            trace_source="main",
            trace_owner=task.id,
            changes=ChangesRecorder(self.changes, task.id, Path(task.workspace)),
        )

    def _prepare_new_round(
        self, task: Task, injection: Optional[SkillInjection] = None
    ) -> AgentState:
        """A fresh task starts from zero channels; the plan file seeds the plan."""
        # The directory may have disappeared while the task was queued.
        # Fail before any file tool can recreate its root.
        self._require_workspace(task)
        # A fresh task has no plan file yet, so the lenient path is nearly
        # unreachable here — but a lock must never fail the round (#260).
        seeded = self._seed_plan_lenient(task) or {
            "plan_text": "",
            "plan_version": 0,
            "plan_hash": "",
        }
        state = initial_agent_state(
            task_id=task.id,
            user_input=injection.apply(task.user_input) if injection else task.user_input,
            mode=task.mode.value,
            round_no=self._round_number(task),
            plan_text=seeded["plan_text"],
            plan_version=seeded["plan_version"],
            plan_hash=seeded["plan_hash"],
        )
        state["skill_injections"] = []
        self._record_skill_injection(state, injection)
        return state

    def _record_skill_injection(
        self, state: AgentState, injection: Optional[SkillInjection]
    ) -> None:
        """Freeze this round's audit in checkpoint state and log-only trace."""
        if injection is None:
            return
        audit = list(injection.audit)
        state["skill_injections"] = audit
        if self._trace is not None:
            self._trace.log_event(
                state["task_id"],
                "skills_injected",
                {"content": injection.content, "skills": audit, "round": state["round_no"]},
            )

    def _prepare_restored_round(
        self, graph: Any, task: Task, *, user_text: Optional[str] = None,
        injection: Optional[SkillInjection] = None,
    ) -> AgentState:
        """Seed a resumed / continued round from the durable checkpoint.

        The previous run ended at END, so this invoke starts a fresh pass from
        START over the restored channels — the conversation keeps growing
        instead of being replayed or reset. Reset *control* flags only; plan /
        steps survive.
        """
        # Bounded re-read (Issue #23): resume() already proved a durable
        # checkpoint exists, but under load the freshly mounted store can
        # expose the tuple a beat before its channel values are readable.
        # Retrying the read keeps a legitimately-admitted resume from
        # spuriously FAILEDing; reject semantics are untouched.
        values = self._read_restorable_state(graph, task.id)
        # cast 在运行时是恒等函数：快照读回来是个普通 dict，而 _active_states
        # 的类型面是 AgentState（TypedDict），这里只把两者对齐，不改任何行为。
        restored = cast(AgentState, values)
        if user_text is not None:
            content = injection.apply(user_text) if injection else user_text
            restored.setdefault("messages", []).append(
                {"role": "user", "content": content}
            )
        # The plan file is the source of truth; seed it over the checkpoint.
        # Lenient (#260): a transient lock keeps the checkpoint's plan
        # instead of failing the round.
        seeded = self._seed_plan_lenient(task)
        if seeded is not None:
            restored["plan_text"] = seeded["plan_text"]
            restored["plan_version"] = max(
                seeded["plan_version"], int(restored.get("plan_version", 0))
            )
            restored["plan_hash"] = seeded["plan_hash"]
        restored["mode"] = task.mode.value
        restored["status"] = "RUNNING"
        restored["stop_requested"] = False
        restored["_current_tool_calls"] = []
        restored["_last_action"] = ""
        restored["final_answer"] = ""
        restored["stop_reason"] = ""
        restored["error"] = ""
        # Budget is per round; step_index stays cumulative for record ids.
        restored["round_steps"] = 0
        restored["round_no"] = self._round_number(task)
        if user_text is not None:
            restored["skill_injections"] = []
            self._record_skill_injection(restored, injection)
        else:
            restored.setdefault("skill_injections", [])
        return restored

    # ── control ──
    def kill_background(self, task_id: str) -> int:
        """Reap shell background trees owned by ``task_id`` (S1 / #148 F3)."""
        killed = 0
        for tool in self._tools:
            if isinstance(tool, ShellTool):
                killed += tool.kill_background(task_id)
        return killed

    def stop(self, task_id: str) -> Dict[str, Any]:
        """Ask the live run to stop; a parked task is left alone.

        The stop flag is authoritative for checkpointer-backed runs (nodes poll
        it because their state dicts are per-superstep copies). It is set ONLY
        when the run is still live: on a parked/completed record nothing would
        pop it (a task's flag is cleared in its run teardown), so a harmless
        second click — or a stop against a parked task — would otherwise poison
        the next continuation, which the first node entry would then abort.
        """
        task = self.persistence.load_task(task_id)
        # Background trees outlive their call; a parked task still owns them.
        self.kill_background(task_id)
        live = task is not None and task.status in (
            TaskStatus.RUNNING,
            TaskStatus.PENDING,
        )
        st = self._active_states.get(task_id)
        if st is not None or live:
            if st is not None:
                st["stop_requested"] = True
            self._stop_flags[task_id] = True

        if live and task is not None:
            self._mutate_task(
                task,
                changes={
                    "status": TaskStatus.INTERRUPTED,
                    "stop_reason": STOP_REASON_USER_STOP,
                    "updated_at": _now(),
                },
                strict=True,
            )
            # Claim the announcement before publishing: _finalize_terminal will
            # see the claim and stay quiet, so a human stop is one event, not two.
            if self._claim_interrupt(task_id):
                # The persisted record may still carry the previous round's
                # steps (steps are saved at park time); the live state owns
                # the round the stop actually ends. Without it a stop during
                # round N+1 would look older than the stream and be discarded
                # as a replay (S8).
                active_round = int(st.get("round_no", 0) or 0) if st else 0
                active_step = (int(st.get("step_index", 0) or 0) or None) if st else None
                self.event_bus.publish(
                    task_id,
                    "task_interrupted",
                    {
                        "task_id": task_id,
                        "status": TaskStatus.INTERRUPTED.value,
                        "stop_reason": STOP_REASON_USER_STOP,
                        **self._task_event_revision(
                            task,
                            round_no=active_round or None,
                            step=active_step,
                        ),
                    },
                )
            return {"ok": True, "status": TaskStatus.INTERRUPTED.value}
        return {"ok": True, "status": task.status.value if task else "UNKNOWN"}

    def _claim_interrupt(self, task_id: str) -> bool:
        """Claim the one ``task_interrupted`` announcement for this run.

        ``stop()`` and ``_finalize_terminal`` can race inside the window where
        finalize has published but not yet persisted the parked status; claiming
        under the manager lock makes "one stop, one event" hold either way.
        """
        with self._lock:
            if task_id in self._interrupt_announced:
                return False
            self._interrupt_announced.add(task_id)
            return True

    def is_stop_flagged(self, task_id: str) -> bool:
        """Peek (not consume) the authoritative stop signal — nodes poll this
        every cycle. A task's own flag is popped in run
        teardown; a sub-agent's is popped by the executor's done callback
        (Issue #71), since a subtask never enters ``_active_states``."""
        return self._stop_flags.get(task_id, False)

    # ── #330: the host surface the agent nodes / subtask executor use ──
    def request_stop(self, task_id: str) -> None:
        """Set the stop flag for a run that has no teardown of its own.

        Only a subtask uses this: ``stop()`` parks a task *record*, while a
        subtask is not a record — the executor sets the flag and clears it from
        the future's done callback (Issue #71).
        """
        self._stop_flags[task_id] = True

    def clear_stop(self, task_id: str) -> None:
        """Drop a flag set by :meth:`request_stop` (unconditional pop)."""
        self._stop_flags.pop(task_id, None)

    @property
    def tool_face(self) -> List[BaseTool]:
        """The mounted tool instances; a subtask narrows this by tier."""
        return self._tools

    # ── spec Issue #4: checkpoint-backed resume ──
    def _invoke_kwargs(self) -> Dict[str, Any]:
        """Extra ``invoke`` kwargs: durability is only asked for when mounted.

        langgraph 1.2.11 warns that ``durability`` has no effect without a
        checkpointer — and then trips over it anyway (``SyncPregelLoop`` has no
        ``_put_checkpoint_fut``, so a ``"sync"`` run dies with AttributeError on
        the first superstep). A refused pre-migration store leaves us in exactly
        that no-checkpointer state, and it must degrade to "resume unavailable",
        never to "tasks crash". Caught by
        test_new_tasks_run_one_round_with_refused_store_but_cannot_continue.
        """
        return {"durability": _DURABILITY} if self._checkpointer is not None else {}

    def _thread_config(self, task_id: str) -> Dict[str, Any]:
        """LangGraph runnable config under the thread_id == task_id convention.

        Also lifts the default recursion limit (25). The loop runs 2 nodes per
        cycle (agent→tool), so ×8 leaves ample headroom — the limit is a ceiling,
        not a budget.
        """
        return {
            "configurable": {"thread_id": task_id},
            # Same round-start snapshot as the runtime (and subagents): a save
            # between _build_runtime and invoke cannot resize this round's cap.
            "recursion_limit": self.round_max_steps_for(task_id) * 8 + 20,
        }

    def _has_checkpoint(self, task_id: str) -> bool:
        """True when a durable snapshot exists under thread_id == task_id.

        Double-probes with a short grace pause: the first superstep's put can
        land a few hundred ms after stop() flips the persisted status, so one
        confirmation round avoids false "legacy / no checkpoint" errors.
        """
        if self._checkpointer is None:
            return False
        for attempt in range(2):
            try:
                if self._checkpointer.get_tuple(self._thread_config(task_id)) is not None:
                    return True
            except Exception:
                logger.exception("checkpoint lookup failed for %s", task_id)
                return False
            if attempt == 0:
                time.sleep(0.3)
        return False

    def _no_checkpoint_error(self, task_id: str) -> RuntimeError:
        """The resume/continue 409 text for a missing snapshot.

        A degraded store carries its own remediation (same text as the startup
        log); the fallback covers checkpoints switched off by settings and a
        legacy task that never wrote one. Both paths must give the operator a
        remedy that does not contradict the startup log (#253 AC2).
        """
        if self.checkpoint_degraded_reason:
            return RuntimeError(
                f"no checkpoint found for task {task_id} "
                f"(checkpointing is degraded: {self.checkpoint_degraded_reason})"
            )
        return RuntimeError(
            f"no checkpoint found for task {task_id} "
            "(checkpoints disabled, this task predates them, or the "
            "store was refused for its format — see the startup log)"
        )

    def _redact_step(self, step: Dict[str, Any]) -> Dict[str, Any]:
        """Persist tool arguments redacted; dispatch already saw the raw copy."""
        calls = []
        for call in step.get("tool_calls") or []:
            call = dict(call)
            if "input" in call:
                call["input"] = redact_structure(call["input"], self.redact)
            calls.append(call)
        redacted = {**step, "tool_calls": calls}
        # D-38: the persisted reasoning is the display copy — redacted and
        # bounded; state.messages keeps the raw trace for the next turn.
        if redacted.get("reasoning"):
            redacted["reasoning"] = self.redact_reasoning(str(redacted["reasoning"]))
        return redacted

    def _finalize_terminal(self, task: Task, final: Dict[str, Any]) -> None:
        """Map a finished run onto the persisted task record.

        Shared by run(), resume() and _continue_run(). Publishes the outcome
        BEFORE persisting the settled status so an observer polling get_task()
        never sees it ahead of the event.

        Since #139 there is no COMPLETED: a run that ended (round done, human
        stop, spent budget) is ``INTERRUPTED`` (停下), an error is ``FAILED``.
        A human stop already published ``task_interrupted`` from stop(); every
        other park publishes it here — one event per stop, whichever caused it.

        The record is prepared as a detached candidate and committed through
        the same one-dump batch path as startup reconciliation (#337). A failed
        dump leaves the live record and ``tasks.json`` on their previous state;
        events have still been published (the D-10 trade-off documented on
        ``_mutate_task``).
        """
        candidate = task.model_copy(deep=True)
        status = final.get("status") or "FAILED"
        # #364a: the final reason is authoritative; a stop() that raced this
        # finalize already wrote user_stop, so preserve that cause if the
        # checkpoint state did not carry one.
        reason = ""
        if status == TaskStatus.INTERRUPTED.value:
            reason = str(final.get("stop_reason") or "")
            if reason not in STOP_REASONS:
                # A stop() racing finalize already persisted user_stop; keep
                # that cause even if the checkpoint state carries none.
                reason = (
                    STOP_REASON_USER_STOP
                    if final.get("stop_requested")
                    or task.stop_reason == STOP_REASON_USER_STOP
                    else ""
                )
        # #343: a round is over (park / stop / error) — re-read every touched
        # file into its after sidecar before the record is persisted.
        try:
            self.changes.finalize_round(
                candidate.id,
                int(final.get("round_no", 1) or 1),
                Path(candidate.workspace),
            )
        except Exception:
            logger.warning("changes finalize failed for %s", candidate.id, exc_info=True)
        candidate.steps = [
            StepRecord(**self._redact_step(s)) for s in final.get("steps", [])
        ]
        self._settle_in_flight_steps(candidate)
        candidate.plan_version = int(
            final.get("plan_version", candidate.plan_version)
        )
        candidate.plan_hash = str(final.get("plan_hash", candidate.plan_hash))
        candidate.final_answer = self.redact(final.get("final_answer", "") or "")
        candidate.stop_reason = reason
        candidate.conversation = self._stamp_round_stop_reason(
            self._merge_round_turns(
                candidate.conversation,
                self._conversation_from(final.get("messages")),
                candidate.final_answer,
            ),
            reason,
        )
        candidate.error = (
            self.redact(final["error"]) if final.get("error") else None
        )
        candidate.subtasks = [SubTask(**st) for st in final.get("subtasks", [])]
        candidate.updated_at = _now()
        # Flip the status last: a poll between assignments must never see
        # "parked" carrying the previous round's steps (the redaction walk
        # above widened that window).
        candidate.status = TaskStatus(status)
        if status == "FAILED":
            self.event_bus.publish(
                candidate.id,
                "task_failed",
                {
                    "task_id": candidate.id,
                    "error": candidate.error or "unknown error",
                    **self._task_event_revision(
                        candidate, step=int(final.get("step_index", 0) or 0)
                    ),
                },
            )
        elif self._claim_interrupt(candidate.id):
            # Claim-and-publish under one contract, so a stop() racing this
            # finalize cannot also announce the same park.
            interrupted: Dict[str, Any] = {
                "task_id": candidate.id,
                "status": status,
                "stop_reason": candidate.stop_reason,
                **self._task_event_revision(
                    candidate, step=int(final.get("step_index", 0) or 0)
                ),
            }
            if candidate.stop_reason == STOP_REASON_STEP_BUDGET:
                # The round-start snapshot, not the live setting (and not a
                # round_steps coincidence): a mid-round save cannot rewrite it.
                interrupted["limit"] = self.round_max_steps_for(candidate.id)
            self.event_bus.publish(
                candidate.id,
                "task_interrupted",
                interrupted,
            )
        if not self.persistence.save_tasks([candidate]):
            logger.error(
                "could not persist finalized task %s (%s); "
                "tasks.json was left unchanged",
                candidate.id,
                status,
            )
            return
        # Keep the caller's reference live too: save_tasks updates the store's
        # record, which may be a different object when the task was detached.
        task.adopt(candidate)

    @staticmethod
    def _stamp_round_stop_reason(
        turns: List[ChatTurn], reason: str
    ) -> List[ChatTurn]:
        """Attach this round's structured stop cause to its own turns (#395).

        The last user turn anchors the round (it exists even when the round
        produced no answer, e.g. ``user_stop``); the closing assistant turn
        carries the same value when one was appended (model answer or the
        deterministic system closing). Earlier rounds are never touched.
        ``reason == ""`` (FAILED / unknown) clears any stale value on this
        round's turns so a resumed round cannot keep an old label.
        """
        last_user = -1
        for index, turn in enumerate(turns):
            if turn.role == "user":
                last_user = index
        if last_user < 0:
            return turns
        stamped = list(turns)
        for index in range(last_user, len(stamped)):
            if stamped[index].stop_reason:
                stamped[index] = stamped[index].model_copy(
                    update={"stop_reason": ""}
                )
        if not reason:
            return stamped
        stamped[last_user] = stamped[last_user].model_copy(
            update={"stop_reason": reason}
        )
        if last_user < len(stamped) - 1 and stamped[-1].role == "assistant":
            stamped[-1] = stamped[-1].model_copy(update={"stop_reason": reason})
        return stamped

    def _merge_round_turns(
        self, settled: List[ChatTurn], rebuilt: List[ChatTurn], final_answer: str
    ) -> List[ChatTurn]:
        """Append what this round added to the settled round ledger (#265).

        ``rebuilt`` comes from ``final["messages"]``: compression may already
        have dropped early rounds, and the message face keeps at most one plan
        note (``nodes._drop_plan_notes``). Replacing the ledger with it would
        erase settled turns and let the next round number collide, so it only
        contributes the two things a round can add: a plan note that is not in
        the ledger yet (a plan edit or this round's note answer), and the
        answer the final messages actually carry. Older notes stay where they
        are — each one is its round's answer.
        """
        kept = list(settled)
        note: Optional[ChatTurn] = None
        answer: Optional[ChatTurn] = None
        for turn in reversed(rebuilt):
            if turn.role != "assistant":
                continue
            if answer is None:
                answer = turn
            if note is None and plan_file.is_plan_note(turn.content):
                note = turn
            if answer is not None and note is not None:
                break
        note_text = self.redact(note.content) if note is not None else ""
        if note_text and not any(
            turn.role == "assistant" and turn.content == note_text for turn in kept
        ):
            kept.append(ChatTurn(role="assistant", content=note_text))

        # A provider error settles without appending an assistant message; the
        # last rebuilt assistant is then an earlier round's answer.
        if answer is None or self.redact(answer.content) != final_answer:
            return kept
        last = kept[-1]
        if last.role == "assistant" and last.content == final_answer:
            return kept
        return [*kept, ChatTurn(role="assistant", content=final_answer)]

    @staticmethod
    def _task_event_revision(
        task: Optional[Task],
        *,
        round_no: Optional[int] = None,
        step: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Revision stamp for a task-level event (S8 / #334).

        Task-level events carry the highest round the record has reached (or
        the round about to start for a resume) plus the plan version. When the
        publisher knows the live step index it includes `step` too — the state
        can be ahead of the persisted record while a round is in flight, and
        the web store must be able to tell that park from an older replay.
        """
        if task is None:
            return {}
        if round_no is None:
            rounds = [record.round for record in task.steps]
            round_no = max(rounds) if rounds else 1
        if step is None and task.steps:
            step = max(record.index for record in task.steps)
        revision: Dict[str, Any] = {
            "round": round_no,
            "plan_version": task.plan_version,
        }
        if step is not None:
            revision["step"] = step
        return revision

    @staticmethod
    def _round_number(task: Task) -> int:
        """1-based conversation round for the run about to start (#265).

        One user turn opens one round — counting the persisted turns is the one
        definition every entry point uses (first run, resume, continuation).
        Every record the app writes opens with its user turn; the floor keeps a
        hand-edited record (non-empty ledger without one) from stamping round 0,
        which the step validator would refuse on the next load.
        ``_merge_round_turns`` never replaces settled turns, so compression
        cannot shrink the ledger beneath the counter.
        """
        return max(1, sum(1 for turn in task.conversation if turn.role == "user"))

    @staticmethod
    def _conversation_from(messages: Any) -> List[ChatTurn]:
        """User/assistant text turns only (tool traffic lives in ``steps``).

        Assistant turns that carried tool calls are skipped: their ``content``
        is typically a preamble ("Let me look…") and the tool records already
        narrate that step. Empty content is dropped so the stream has no blank
        bubbles.
        """
        turns: List[ChatTurn] = []
        for m in messages or []:
            role = m.get("role")
            if role not in ("user", "assistant"):
                continue
            if role == "assistant" and m.get("tool_calls"):
                continue
            if plan_file.is_plan_message(m.get("content")):
                continue
            content = str(m.get("content") or "").strip()
            if content:
                turns.append(ChatTurn(role=role, content=content))
        return turns

    def _wait_worker_settled(self, task_id: str) -> None:
        """Wait out a worker still unwinding after ``stop()``.

        ``stop()`` persists INTERRUPTED while the worker is still finishing
        through the finish node and committing its last checkpoints. A bounded
        join lets an instant resume / plan edit / continuation never race those
        final writes (worst case the caller waits out a shutdown, reported 409).
        """
        thread = self._threads.get(task_id)
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)
            if thread.is_alive():
                raise RuntimeError(f"task {task_id} is still shutting down")

    def _claim_restored_round(
        self,
        task_id: str,
        *,
        allow_failed: bool,
        user_text: Optional[str] = None,
        injection: Optional[SkillInjection] = None,
    ) -> Dict[str, Any]:
        """Validate and claim one checkpoint-backed round.

        Resume and continuation differ only in admission: ``resume`` accepts a
        parked INTERRUPTED task and adds no turn; a continuation also accepts
        FAILED and appends the user's message (B1 #219). Everything else —
        workspace, plan precheck, live-worker refusal, checkpoint proof, trace
        attach-before-flip and the RUNNING claim — is one compare-and-set under
        the manager lock, so two claims can never both spawn workers on one
        thread_id. Returns the claimed task snapshot taken under the lock.
        """
        self._wait_worker_settled(task_id)
        has_checkpoint = self._has_checkpoint(task_id)
        with self._lock:
            task = self.persistence.load_task(task_id)
            if task is None:
                raise RuntimeError(f"task {task_id} not found")
            if allow_failed:
                if task.status not in (TaskStatus.INTERRUPTED, TaskStatus.FAILED):
                    raise RuntimeError(
                        f"task {task_id} is {task.status.value}; "
                        "only a parked (INTERRUPTED or FAILED) task can continue"
                    )
            elif task.status != TaskStatus.INTERRUPTED:
                raise RuntimeError(
                    f"task {task_id} is {task.status.value}, "
                    "only INTERRUPTED tasks can be resumed"
                )
            self._require_workspace(task)
            # Read the plan before accepting the round: a non-UTF-8 file is a
            # readable 409 here, not a worker crash after the claim is taken.
            self._seed_plan(task)
            live = self._threads.get(task_id)
            if live is not None and live.is_alive():
                raise RuntimeError(f"task {task_id} is already running")
            if not has_checkpoint:
                raise self._no_checkpoint_error(task_id)
            # Flip to RUNNING inside the lock: any second claim now sees
            # RUNNING and is rejected; a concurrent stop() flips it back and
            # the worker re-checks before proceeding.
            # Open the trace BEFORE flipping the record: a trace-file failure
            # must leave the task parked, never RUNNING without a worker.
            self._attach_trace(task_id, strict=True)
            conversation = list(task.conversation)
            if user_text is not None:
                conversation.append(ChatTurn(
                    role="user", content=user_text,
                    skills=list(dict.fromkeys(item["name"] for item in injection.audit))
                    if injection else [],
                ))
            changes: Dict[str, Any] = {
                "status": TaskStatus.RUNNING,
                # #364a: the new round starts without the previous park's cause.
                "stop_reason": "",
                # #395 rework: a new attempt re-stamps its own cause on settle;
                # clear the current round's stale per-turn cause now so an early
                # exit (superseded / stop) or crash cannot keep the old label.
                "conversation": self._stamp_round_stop_reason(conversation, ""),
                "updated_at": _now(),
            }
            if allow_failed:
                # B1 (#219): a new round starts clean; the previous failure
                # reason must not linger on a task that is running again.
                changes["error"] = None
            try:
                self._mutate_task(task, changes=changes, strict=True)
            except PersistenceError:
                self._close_trace_quietly(task_id)
                raise
            self.event_bus.publish(
                task_id,
                "task_resumed",
                {
                    "task_id": task_id,
                    "status": TaskStatus.RUNNING.value,
                    **self._task_event_revision(
                        task, round_no=self._round_number(task)
                    ),
                },
            )
            return task.model_dump(mode="json")

    def resume(self, task_id: str) -> Dict[str, Any]:
        """Continue an INTERRUPTED task from its last durable checkpoint.

        Validates synchronously (state + live-thread + checkpoint existence),
        then hands execution to a worker thread mirroring create_task().
        Raises RuntimeError with an actionable message when resuming is
        impossible — callers map that to HTTP 409.
        """
        self._claim_restored_round(task_id, allow_failed=False)

        t = threading.Thread(target=self._resume_run, args=(task_id,), daemon=True)
        self._threads[task_id] = t
        t.start()
        return {"ok": True, "status": TaskStatus.RUNNING.value}

    def _read_restorable_state(
        self,
        graph: Any,
        task_id: str,
        attempts: int = 5,
        pause: float = 0.2,
    ) -> Dict[str, Any]:
        """Read the checkpoint channel values to resume from, tolerating a
        transient empty read.

        ``resume()`` admits a task only after ``_has_checkpoint`` saw a durable
        snapshot (``get_tuple(...) is not None``), but the execution-side read
        here uses a stricter criterion -- non-empty ``channel_values``. Under CI
        / IO load the freshly mounted store can expose the checkpoint tuple a
        beat before its values are readable, so a single read can come back
        empty for a checkpoint that genuinely exists (Issue #23). Re-read a
        bounded number of times before giving up, mirroring ``_has_checkpoint``'s
        double-probe, so a legitimately-admitted resume never spuriously FAILEDs.

        This retries ONLY the read. Every reject semantic (non-INTERRUPTED, no
        checkpoint) is enforced earlier in ``resume()`` and is untouched here; a
        state still empty after the budget raises the original
        ``empty checkpoint state`` error.
        """
        values: Dict[str, Any] = {}
        for attempt in range(max(1, attempts)):
            snap = graph.get_state(self._thread_config(task_id))
            values = dict(snap.values or {})
            if values:
                return values
            if attempt < attempts - 1:
                time.sleep(pause)
        raise RuntimeError(f"empty checkpoint state for task {task_id}")

    def _resume_run(self, task_id: str) -> None:
        """One round restored from the checkpoint (#330 shared core)."""
        self._execute_round(
            task_id,
            self._prepare_restored_round,
            entry="resume",
            require_running=True,
            flip_running=False,
        )

    # ── #139: multi-turn continuation (one task = one conversation) ──
    def send_message(
        self, task_id: str, text: str, skills: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """Say one more thing to a parked task and continue from there.

        ADR 0008 decisions 1 / 4 / 5: a round ends with no tool call, the task
        parks, and the next message resumes the SAME conversation (thread_id and
        checkpoint included) instead of starting a new task. Raises RuntimeError
        for callers to map to 409, like resume().
        """
        text = (text or "").strip()
        if not text:
            raise RuntimeError("message is empty")
        task = self.persistence.load_task(task_id)
        if task is None:
            raise RuntimeError(f"task {task_id} not found")
        injection = self._resolve_skill_injection(skills or [], Path(task.workspace))
        return self._continue(task_id, user_text=text, injection=injection)

    def set_mode(self, task_id: str, mode: str) -> Dict[str, Any]:
        """Flip the sticky task switch; it takes effect on the next round."""
        try:
            chosen = TaskMode(mode)
        except ValueError:
            raise RuntimeError(f"unknown mode {mode!r} (expected plan or build)") from None
        with self._lock:
            task = self.persistence.load_task(task_id)
            if task is None:
                raise RuntimeError(f"task {task_id} not found")
            self._mutate_task(
                task,
                changes={"mode": chosen, "updated_at": _now()},
                strict=True,
            )
        return {"ok": True, "mode": chosen.value}

    def get_plan(self, task_id: str) -> Dict[str, Any]:
        task = self.persistence.load_task(task_id)
        if task is None:
            raise RuntimeError(f"task {task_id} not found")
        text = plan_file.read_plan(Path(task.workspace), task_id)
        return {"text": text, "version": task.plan_version if text.strip() else 0}

    def set_plan(self, task_id: str, text: str) -> Dict[str, Any]:
        """Replace the plan file of a parked task; the next round rereads it.

        A failed task counts as parked (B1): its checkpoint is intact and the
        next message can continue from it, so the plan stays editable.
        """
        # Same window as resume: stop() settles the record before the worker
        # commits its last state. Wait the worker out rather than racing it.
        self._wait_worker_settled(task_id)
        with self._lock:
            task = self.persistence.load_task(task_id)
            if task is None:
                raise RuntimeError(f"task {task_id} not found")
            if task.status not in (TaskStatus.INTERRUPTED, TaskStatus.FAILED):
                raise RuntimeError(
                    f"task {task_id} is {task.status.value}; "
                    "the plan can only be edited while the task is parked "
                    "(INTERRUPTED or FAILED)"
                )
            self._require_workspace(task)
            previous_plan = plan_file.read_plan(Path(task.workspace), task_id)
            try:
                plan_file.write_plan(Path(task.workspace), task_id, text)
            except ValueError as exc:
                raise RuntimeError(str(exc)) from None
            digest = plan_file.plan_hash(text)
            next_version = task.plan_version
            if text.strip() and digest != task.plan_hash:
                next_version += 1
            try:
                self._mutate_task(
                    task,
                    changes={
                        "plan_version": next_version,
                        "plan_hash": digest,
                        "updated_at": _now(),
                    },
                    strict=True,
                )
            except PersistenceError:
                # The plan file is a second store: restore it too, otherwise the
                # record and the file disagree about which plan is current.
                try:
                    plan_file.write_plan(Path(task.workspace), task_id, previous_plan)
                except (OSError, ValueError):
                    logger.exception("plan file rollback failed for task %s", task_id)
                raise
            version = next_version
        return {"ok": True, "version": version}

    def _continue(
        self, task_id: str, *, user_text: Optional[str],
        injection: Optional[SkillInjection] = None,
    ) -> Dict[str, Any]:
        """Validate, claim and start one continuation round.

        Same compare-and-set discipline as resume(): the status flip happens
        under the manager lock so two concurrent senders can never both spawn a
        worker on one thread_id. A continuation always needs a durable
        checkpoint — that is what "接着跑，含进程重启后" is built on.

        A failed task counts as parked (B1 #219): its record keeps the
        checkpoint of the failed round, so one more message continues the same
        conversation instead of forcing a new task. ``resume`` stays
        INTERRUPTED-only; only this message path admits FAILED.
        """
        snapshot = self._claim_restored_round(
            task_id, allow_failed=True, user_text=user_text, injection=injection
        )

        t = threading.Thread(
            target=self._continue_run,
            args=(task_id, user_text, injection),
            daemon=True,
        )
        self._threads[task_id] = t
        t.start()
        return {"ok": True, "status": TaskStatus.RUNNING.value, "task": snapshot}

    def _continue_run(
        self, task_id: str, user_text: Optional[str],
        injection: Optional[SkillInjection] = None,
    ) -> None:
        """One more round on an existing conversation (#330 shared core)."""

        def prepare(graph: Any, task: Task) -> AgentState:
            return self._prepare_restored_round(
                graph, task, user_text=user_text, injection=injection
            )

        self._execute_round(
            task_id,
            prepare,
            entry="continuation",
            require_running=True,
            flip_running=False,
        )
