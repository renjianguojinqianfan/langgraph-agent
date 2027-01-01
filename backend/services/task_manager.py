"""Task lifecycle orchestration and LangGraph worker management."""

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

if TYPE_CHECKING:
    from ..core.mcp.client import McpClientManager

logger = get_logger("task_manager")

REASONING_TRUNCATE_LIMIT = 8000

IN_FLIGHT_TOOL_CALL_TEXT = "interrupted before the tool call returned"

# sync completes each checkpoint before the next superstep; async races resume.
_DURABILITY: Durability = "sync"

# SqliteSaver ignores PRAGMA user_version, so this codebase owns the format stamp.
CHECKPOINT_FORMAT_VERSION = 2

_CHECKPOINT_FORMAT_DOC = "docs/migration-langgraph-1x.md"


def _count_store_rows(conn) -> int:
    total = 0
    # Either table alone can pin a resumable checkpoint.
    for table in ("checkpoints", "writes"):
        exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if exists:
            total += int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    return total


def _inspect_checkpoint_store(db_path: Path) -> tuple[bool, str, str]:
    if not db_path.exists():
        return True, "new", "no store yet"
    import sqlite3

    try:
        # Read-only inspection avoids WAL checkpoint side effects on refusal.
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
    except Exception as exc:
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
        self._default_workspace = normalize_workspace(
            default_workspace or settings.artifacts_path
        )
        self.models = model_store or ModelStore(settings)
        self.runtime_settings = RuntimeSettingsStore(
            settings, model_window_provider=self.default_context_window
        )
        self._injected_llm = llm_client
        self._llm = llm_client or create_llm_client(settings)
        self._llm_factory = llm_factory
        self._llm_clients: Dict[str, LLMClient] = {}
        self._known_secrets: set[str] = set()
        self._round_models: Dict[str, tuple[str, LLMClient]] = {}
        self._round_max_steps: Dict[str, int] = {}
        self._round_context_budget: Dict[str, tuple[int, str]] = {}
        self._round_context_windows: Dict[str, int | None] = {}
        self._round_compress_strategies: Dict[str, str] = {}
        if packages is not None:
            self.packages = validate_packages(packages)
        elif plugins is not None:
            self.packages = plugins.packages
        else:
            self.packages = resolve_effective_plugins(settings).packages
        self.injection_fragments = injection_fragments(self.packages)
        enabled_names = enabled_tool_names(self.packages)
        if tools is None:
            self._tools = build_tools(settings, names=enabled_names)
        else:
            self._tools = [
                tool
                for tool in tools
                if (owner := package_for_tool(tool.name)) is None
                or owner in self.packages
            ]
        self.changes = ChangesStore(settings)
        self._subagent_enabled = (
            subagent_package_enabled(self.packages) and settings.subagent_enabled
        )
        self._subagent = (
            SubAgentExecutor(self, settings, self.changes)
            if self._subagent_enabled
            else None
        )
        self._mcp: Optional[McpClientManager] = None
        self._load_mcp_tools(settings)
        if not self._subagent_enabled:
            self._tools = [t for t in self._tools if t.name != "spawn_subagent"]
        self._tool_schemas = [t.to_openai_schema() for t in self._tools]
        self._wire_injected_tools()
        actual_names = {tool.name for tool in self._tools}
        static_enabled = enabled_tool_names(self.packages)
        mounted = mounted_tool_names(
            self.packages,
            subagent_enabled=self._subagent_enabled,
            extra_names=(
                name for name in actual_names if name not in static_enabled
            ),
        )
        self.assembled_tool_names: frozenset[str] = frozenset(
            name for name in mounted if name in actual_names
        )
        warn_unmatched_rules(
            DangerPolicy.from_settings(settings).rules,
            [tool.name for tool in self._tools],
        )
        self._trace: Optional[TraceRecorder] = TraceRecorder(settings) if settings.trace_enabled else None

        self._lock = threading.Lock()
        self._active_states: Dict[str, AgentState] = {}
        self._threads: Dict[str, threading.Thread] = {}
        self._shutdown_complete = False
        # LangGraph supersteps copy state; nodes poll these manager-level flags.
        self._stop_flags: Dict[str, bool] = {}
        self._interrupt_announced: set[str] = set()
        self._checkpointer: Any = None
        self._checkpoint_conn: Any = None
        self.checkpoint_degraded_reason: Optional[str] = None
        if settings.checkpoint_enabled:
            self._mount_checkpointer(settings)
        self._reconcile_orphans()
        self._reconcile_changes()

    def _reconcile_changes(self) -> None:
        tasks = self.persistence.list_all()
        removed = self.changes.reconcile({task.id for task in tasks})
        if removed:
            logger.warning("Removed %d orphan changes director(ies)", removed)
        for task in tasks:
            try:
                self.changes.finalize_task(task.id, Path(task.workspace))
            except Exception:
                logger.warning("changes finalize failed for %s", task.id, exc_info=True)

    def _mount_checkpointer(self, settings: Settings) -> None:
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
            # A predecessor may still be committing its final checkpoint.
            conn = sqlite3.connect(
                str(db_path),
                check_same_thread=False,
                timeout=10.0,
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
        try:
            conn.execute(f"PRAGMA user_version = {int(CHECKPOINT_FORMAT_VERSION)}")
            conn.commit()
        except Exception as exc:
            try:
                conn.close()
            except Exception:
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
            # Windows cannot unlink a JSONL file while its handle remains open.
            self._trace.close(task_id)
        except Exception:
            logger.exception("trace cleanup failed for %s", task_id)

    def _reconcile_orphans(self) -> None:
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
            except Exception:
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

    def _wire_injected_tools(self) -> None:
        for t in self._tools:
            if isinstance(t, SpawnSubagentTool):
                t.executor = self._subagent
            elif isinstance(t, ShellTool):
                t.stop_checker = self._current_task_stopped

    def _current_task_stopped(self) -> bool:
        task_id = get_current_task_id()
        if not task_id:
            return False
        return self.is_stop_flagged(task_id)

    def _load_mcp_tools(self, settings: Settings) -> None:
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
        except Exception as exc:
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

    @staticmethod
    def _release_step(label: str, action: Callable[[], None]) -> bool:
        try:
            action()
        except Exception as exc:
            logger.warning("shutdown: %s failed: %s", label, exc)
            return False
        logger.info("shutdown: %s done", label)
        return True

    def wait_for_idle(self, timeout: float = 5.0) -> bool:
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
        if getattr(self, "_shutdown_complete", False):
            logger.info("shutdown: already complete; nothing to release")
            return True
        logger.info("shutdown: begin")
        failed = False
        mcp = getattr(self, "_mcp", None)
        if mcp is not None:
            failed = not self._release_step("MCP cleanup", mcp.cleanup)
            self._mcp = None
        alive = 0
        for th in list(getattr(self, "_threads", {}).values()):
            if th is not threading.current_thread() and th.is_alive():
                th.join(timeout=5.0)
                if th.is_alive():
                    alive += 1
        # Clear credentials even when a worker outlives shutdown.
        with self._lock:
            self._known_secrets.clear()
            self._round_models.clear()
        if alive:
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
            # Closing SQLite while workers write can corrupt the WAL and crash native sqlite3.
            failed = not self._release_step("checkpoint connection close", conn.close) or failed
            self._checkpointer = None
            self._checkpoint_conn = None
        if failed:
            logger.warning("shutdown: finished with errors (see the warnings above)")
            return False
        logger.info("shutdown: complete")
        self._shutdown_complete = True
        return True

    @staticmethod
    def _require_workspace(task: Task) -> None:
        if not Path(task.workspace).is_dir():
            raise RuntimeError(f"task workspace no longer exists: {task.workspace}")

    def _build_llm(self, model: ResolvedModel, key: str) -> LLMClient:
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
        if self._injected_llm is not None:
            return self._injected_llm
        if self.settings.use_mock_llm:
            return self._llm
        requested = task.model if task is not None else ""
        with self._lock:
            model = self.models.resolve(requested)
            if model is None:
                raise RuntimeError(
                    f"model {requested!r} no longer exists; switch the task's model"
                )
            client = self._llm_clients.get(model.id)
            if client is None:
                client = self._build_llm(model, self.models.key_for(model.id))
                self._llm_clients[model.id] = client
        return client

    def _pin_round_model(self, task: Task) -> LLMClient:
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
        return (task.model if task is not None else "") or self.models.default_id

    def context_window_for(self, model_id: Optional[str]) -> int | None:
        entry = self.models.get_model(model_id or self.models.default_id)
        return entry.context_window if entry is not None else None

    def default_context_window(self) -> int | None:
        return self.context_window_for(None)

    def redact(self, text: str) -> str:
        secrets = set(self._known_secrets) | self.models.secret_values()
        for secret in secrets:
            if secret:
                text = text.replace(secret, "[redacted]")
        return text

    def trace_sink(
        self, task_id: str
    ) -> Optional[Callable[[str, Dict[str, Any]], bool]]:
        if self._trace is None:
            return None
        recorder = self._trace

        def _sink(event_type: str, data: Dict[str, Any]) -> bool:
            return recorder.log_event(task_id, event_type, data)

        return _sink

    def publish_llm_call(self, task_id: str, payload: Dict[str, Any]) -> None:
        self.event_bus.publish(task_id, "llm_call", payload)

    def redact_reasoning(self, text: str) -> str:
        cleaned = self.redact(str(text or ""))
        return cleaned[:REASONING_TRUNCATE_LIMIT]

    def reasoning_scope_for(self, model_id: Optional[str]) -> str:
        entry = self.models.get_model(model_id or "")
        if entry is None:
            return ""
        provider = self.models.get_provider(entry.provider_id)
        if provider is None:
            return ""
        return f"{provider.id}:{provider.protocol}"

    def set_model(self, task_id: str, model_id: str) -> Dict[str, Any]:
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
            self._llm_clients.clear()
            return self.models.model_public(entry.id)

    def delete_model_entry(self, provider_id: str, model_id: str) -> None:
        with self._lock:
            self.models.delete_model(provider_id, model_id)
            self._llm_clients.pop(model_id, None)

    def test_model(self, model_id: str) -> Dict[str, Any]:
        """Send one minimal request without exposing the key in the response."""
        model = self.models.resolve(model_id)
        if model is None:
            raise KeyError(model_id)
        if self.settings.use_mock_llm:
            return {"ok": True, "note": "mock mode"}
        key = self.models.key_for(model.id)
        if not key:
            return {"ok": False, "error": "key not set"}
        try:
            self._build_llm(model, key).complete(
                [{"role": "user", "content": "ping"}],
                max_tokens=1,
                # OpenCode requires a session id even for this non-conversation probe.
                session_id=uuid.uuid4().hex,
            )
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": self.redact(str(exc))}

    @staticmethod
    def _seed_plan(task: Task) -> Dict[str, Any]:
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
        """Create one conversation with a sticky plan/build mode.

        An omitted workspace uses the launch directory; an omitted model uses the global default.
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
                role="user",
                content=user_input,
                skills=selected_skill_names(skills or []) if injection else [],
            )],
            created_at=now,
            updated_at=now,
        )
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
        if "skills" not in self.packages or not names:
            return None
        injection = resolve_skill_injection(names, Path.home(), workspace)
        return injection if injection.content else None

    @property
    def default_workspace(self) -> str:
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
        """Persist a partial runtime-settings update.

        Omitted fields keep stored values; only an explicit override null clears the token-budget override.
        """
        return self.runtime_settings.save(
            max_steps,
            context_token_budget_override=context_token_budget_override,
            override_provided=override_provided,
            context_compress_strategy=context_compress_strategy,
            strategy_provided=strategy_provided,
        )

    def save_runtime_max_steps(self, max_steps: int) -> RuntimeSettingsSnapshot:
        return self.save_runtime_settings(max_steps=max_steps)

    def round_max_steps_for(self, task_id: str) -> int:
        with self._lock:
            return self._round_max_steps.get(
                task_id, self.runtime_settings.max_steps
            )

    def round_context_budget_for(self, task_id: str) -> tuple[int, str]:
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
        with self._lock:
            if task_id in self._round_context_windows:
                return self._round_context_windows[task_id]
        task = self.persistence.load_task(task_id)
        return self.context_window_for(self.model_id_for(task))

    def round_context_compress_strategy_for(self, task_id: str) -> str:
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

    def _task_is_live(self, task_id: str, task: Task) -> bool:
        if task.status in (TaskStatus.PENDING, TaskStatus.RUNNING):
            return True
        thread = self._threads.get(task_id)
        return thread is not None and thread.is_alive()

    def delete_task(self, task_id: str) -> Dict[str, Any]:
        """Delete task history and artifacts without deleting workspace files."""
        with self._lock:
            task = self.persistence.load_task(task_id)
            if task is None:
                raise KeyError(task_id)
            if self._task_is_live(task_id, task):
                raise RuntimeError(f"task {task_id} is still running; stop it first")
            self.persistence.delete_task(task_id)
        cleanup = self._cleanup_task_artifacts(task_id)
        return {"ok": True, "cleanup": cleanup}

    def delete_workspace_tasks(self, workspace: str) -> int:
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
        """Remove checkpoint and trace artifacts; the task record is authoritative."""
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

    def _start_run(self, task_id: str, injection: Optional[SkillInjection] = None) -> None:
        t = threading.Thread(target=self.run, args=(task_id, injection), daemon=True)
        self._threads[task_id] = t
        t.start()

    def run(self, task_id: str, injection: Optional[SkillInjection] = None) -> None:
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
        tokens: Optional[Any] = None
        try:
            current = self.persistence.load_task(task_id)
            if current is None:
                logger.warning("%s: unknown task %s", entry, task_id)
                return
            if require_running and current.status != TaskStatus.RUNNING:
                logger.info(
                    "%s of %s superseded by newer state; aborting.",
                    entry.capitalize(),
                    task_id,
                )
                return
            tokens = set_runtime_context(task_id, Path(current.workspace))
            if flip_running:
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
        except Exception as exc:
            message = self.redact(str(exc))
            logger.error("%s crashed for task %s: %s", entry, task_id, message)
            task = self.persistence.load_task(task_id)
            active = self._active_states.get(task_id)
            active_round = int(active.get("round_no", 0) or 0) if active else 0
            active_step = (int(active.get("step_index", 0) or 0) or None) if active else None
            if task is not None:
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
            if self._trace is not None:
                self._trace.close(task_id)

    def _build_runtime(self, task: Task) -> AgentRuntime:
        model_id = self.model_id_for(task)
        context_window = self.context_window_for(model_id)
        snapshot = self.runtime_settings.snapshot_for_window(context_window)
        max_steps = snapshot.max_steps
        context_budget = snapshot.context_token_budget
        context_budget_source = snapshot.context_token_budget_source
        context_compress_strategy = snapshot.context_compress_strategy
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
        self._require_workspace(task)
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
        self._record_skill_injection(state, injection)
        return state

    def _record_skill_injection(
        self, state: AgentState, injection: Optional[SkillInjection]
    ) -> None:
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
        values = self._read_restorable_state(graph, task.id)
        restored = cast(AgentState, values)
        if user_text is not None:
            content = injection.apply(user_text) if injection else user_text
            restored.setdefault("messages", []).append(
                {"role": "user", "content": content}
            )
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
        restored["round_steps"] = 0
        restored["round_no"] = self._round_number(task)
        if user_text is not None:
            restored["skill_injections"] = []
            self._record_skill_injection(restored, injection)
        else:
            restored.setdefault("skill_injections", [])
        return restored

    def kill_background(self, task_id: str) -> int:
        killed = 0
        for tool in self._tools:
            if isinstance(tool, ShellTool):
                killed += tool.kill_background(task_id)
        return killed

    def stop(self, task_id: str) -> Dict[str, Any]:
        task = self.persistence.load_task(task_id)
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
            if self._claim_interrupt(task_id):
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
        with self._lock:
            if task_id in self._interrupt_announced:
                return False
            self._interrupt_announced.add(task_id)
            return True

    def is_stop_flagged(self, task_id: str) -> bool:
        return self._stop_flags.get(task_id, False)

    def request_stop(self, task_id: str) -> None:
        self._stop_flags[task_id] = True

    def clear_stop(self, task_id: str) -> None:
        self._stop_flags.pop(task_id, None)

    @property
    def tool_face(self) -> List[BaseTool]:
        return self._tools

    def _invoke_kwargs(self) -> Dict[str, Any]:
        """Pass durability only when a checkpointer is mounted.

        LangGraph 1.2.11 otherwise raises AttributeError because SyncPregelLoop lacks
        checkpoint futures; an unavailable store must not crash new tasks.
        """
        return {"durability": _DURABILITY} if self._checkpointer is not None else {}

    def _thread_config(self, task_id: str) -> Dict[str, Any]:
        return {
            "configurable": {"thread_id": task_id},
            "recursion_limit": self.round_max_steps_for(task_id) * 8 + 20,
        }

    def _has_checkpoint(self, task_id: str) -> bool:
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
        calls = []
        for call in step.get("tool_calls") or []:
            call = dict(call)
            if "input" in call:
                call["input"] = redact_structure(call["input"], self.redact)
            calls.append(call)
        redacted = {**step, "tool_calls": calls}
        if redacted.get("reasoning"):
            redacted["reasoning"] = self.redact_reasoning(str(redacted["reasoning"]))
        return redacted

    def _finalize_terminal(self, task: Task, final: Dict[str, Any]) -> None:
        candidate = task.model_copy(deep=True)
        status = final.get("status") or "FAILED"
        reason = ""
        if status == TaskStatus.INTERRUPTED.value:
            reason = str(final.get("stop_reason") or "")
            if reason not in STOP_REASONS:
                reason = (
                    STOP_REASON_USER_STOP
                    if final.get("stop_requested")
                    or task.stop_reason == STOP_REASON_USER_STOP
                    else ""
                )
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
            interrupted: Dict[str, Any] = {
                "task_id": candidate.id,
                "status": status,
                "stop_reason": candidate.stop_reason,
                **self._task_event_revision(
                    candidate, step=int(final.get("step_index", 0) or 0)
                ),
            }
            if candidate.stop_reason == STOP_REASON_STEP_BUDGET:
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
        task.adopt(candidate)

    @staticmethod
    def _stamp_round_stop_reason(
        turns: List[ChatTurn], reason: str
    ) -> List[ChatTurn]:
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
        return max(1, sum(1 for turn in task.conversation if turn.role == "user"))

    @staticmethod
    def _conversation_from(messages: Any) -> List[ChatTurn]:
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
            self._seed_plan(task)
            live = self._threads.get(task_id)
            if live is not None and live.is_alive():
                raise RuntimeError(f"task {task_id} is already running")
            if not has_checkpoint:
                raise self._no_checkpoint_error(task_id)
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
                "stop_reason": "",
                "conversation": self._stamp_round_stop_reason(conversation, ""),
                "updated_at": _now(),
            }
            if allow_failed:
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
        self._execute_round(
            task_id,
            self._prepare_restored_round,
            entry="resume",
            require_running=True,
            flip_running=False,
        )

    def send_message(
        self, task_id: str, text: str, skills: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        text = (text or "").strip()
        if not text:
            raise RuntimeError("message is empty")
        task = self.persistence.load_task(task_id)
        if task is None:
            raise RuntimeError(f"task {task_id} not found")
        injection = self._resolve_skill_injection(skills or [], Path(task.workspace))
        return self._continue(task_id, user_text=text, injection=injection)

    def set_mode(self, task_id: str, mode: str) -> Dict[str, Any]:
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
