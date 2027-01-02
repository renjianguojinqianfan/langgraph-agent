"""Sub-agent collaboration (P1 item 2; tool face pinned by issue #56).

The main agent can delegate work to **isolated** sub-agents. Isolation means:

* every subtask runs with its **own** :class:`AgentState` (independent
  ``messages`` / ``plan`` / ``steps``);
* every subtask runs over a **declared capability tier** (:data:`TOOL_TIERS`),
  not over "whatever the parent had" — a potentially dangerous tool is
  structurally absent from the subtask's face rather than present-and-gated;
* every subtask runs with its **own** :class:`AgentRuntime` over the same
  graph (there is no separate subtask topology since #138 removed the confirm
  gate, so a subtask can never recurse or block on a decision that cannot route
  back to the parent);
* subtask internal events are published on the **subtask's own EventBus
  channel** (``<parent>:sub:<hex>``), never on the parent channel.

One entry point: :meth:`SubAgentExecutor.run_subtask`, reached through the
``spawn_subagent`` tool. Issue #56 removed the second entry ("entry B", the
keyword-triggered ``subagent_split`` graph node): a subtask that fired because
the user's phrasing happened to contain "报告" was a side effect nobody approved.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from ...config import Settings
from ...utils.logging import get_logger
from ..runtime_context import (
    get_current_task_id,
    get_current_workspace,
    reset_runtime_context,
    set_runtime_context,
)
from .host import SubAgentHost
from .state import AgentState, initial_agent_state

if TYPE_CHECKING:  # #343 capture seam; services must not join the hot import cycle
    from ...services.changes import ChangesStore

logger = get_logger("agent.subagent")

EXPLORE_TIER = "explore"
EXECUTE_TIER = "execute"

#: Tier -> tool names; execute extends explore with sandbox writes.
_EXPLORE_MEMBERS = [
    "read",
    "ls",
    "glob",
    "grep",
    "load_skill",
    "web_search",
]

TOOL_TIERS: Dict[str, List[str]] = {
    EXPLORE_TIER: _EXPLORE_MEMBERS,
    EXECUTE_TIER: [*_EXPLORE_MEMBERS, "write", "edit"],
}

DEFAULT_TIER = EXECUTE_TIER


class TierError(ValueError):
    """Unknown tier, or a ``tools`` narrowing that this run cannot honor.

    Two shapes of the same refusal (#74): a name outside the tier, and a tier
    member that is not mounted in this run.
    """


def tier_names(tier: str) -> List[str]:
    """Return the declared members of ``tier`` or raise :class:`TierError`."""
    try:
        return TOOL_TIERS[tier]
    except KeyError:
        raise TierError(
            f"unknown tier {tier!r} (expected one of {sorted(TOOL_TIERS)})"
        ) from None


def tier_face_names(tool_names: Any, tier: str) -> List[str]:
    """Return sorted tier members that are actually loaded."""
    loaded = set(tool_names)
    return sorted(name for name in tier_names(tier) if name in loaded)


def resolve_tool_face(
    tools: List[Any],
    tier: str = DEFAULT_TIER,
    subset: Optional[List[str]] = None,
) -> List[Any]:
    """Narrow the loaded face to ``tier`` and optional ``subset``.

    Unknown or unmounted requested names raise :class:`TierError` with the
    currently narrowable names.
    """
    members = set(tier_names(tier))
    if subset is not None:
        loaded = {t.name for t in tools}
        narrowable = ", ".join(tier_face_names(loaded, tier))
        outside = sorted(set(subset) - members)
        if outside:
            raise TierError(
                f"tier {tier!r} does not include {outside}; the tools argument "
                f"can only narrow, never widen. Loaded: {narrowable}"
            )
        unmounted = sorted(set(subset) - loaded)
        if unmounted:
            raise TierError(
                f"tier {tier!r} declares {unmounted} but it is not mounted in "
                f"this run; the tools argument can only narrow to the loaded "
                f"face. Loaded: {narrowable}"
            )
        members &= set(subset)
    return [t for t in tools if t.name in members]


@dataclass
class SubTaskSpec:
    """A single subtask to be executed in isolation."""

    subtask_id: str
    name: str
    instruction: str
    parent_task_id: str = ""
    tier: str = DEFAULT_TIER
    #: Extra narrowing inside ``tier`` (issue #56: narrow-only, validated there).
    tools: Optional[List[str]] = None
    #: The parent round that triggered this spawn (#343 attribution). 0 means
    #: "no round" — a direct caller, or a call outside a tool dispatch.
    round_no: int = 0


@dataclass
class SubTaskResult:
    """Folded result of a subtask (what the parent context actually sees)."""

    subtask_id: str
    name: str
    status: str  # completed | failed
    summary: str = ""
    artifacts: List[str] = field(default_factory=list)
    error: str = ""
    tool_calls_executed: int = 0
    tool_face: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Return a dict compatible with the :class:`SubTask` schema."""
        return {
            "subtask_id": self.subtask_id,
            "name": self.name,
            "status": self.status,
            "summary": self.summary,
            "artifacts": list(self.artifacts),
            "error": self.error or None,
        }


class SubAgentExecutor:
    """Runs isolated subtasks on a bounded thread pool."""

    def __init__(
        self,
        task_manager: SubAgentHost,
        settings: Settings,
        changes: Optional["ChangesStore"] = None,
    ) -> None:
        self.tm = task_manager
        self.settings = settings
        # Subtask writes are captured on the parent round when available (#343).
        self.changes = changes
        self._pool = ThreadPoolExecutor(
            max_workers=max(1, int(settings.subagent_max_concurrency))
        )

    # ── public entry points ──
    def run_subtask(self, spec: SubTaskSpec) -> SubTaskResult:
        """Run one subtask with a wall-clock bound and cooperative cancellation.

        Parent summary events are emitted here, not by the late-finishing worker,
        so exactly one terminal event is published.
        """
        parent = spec.parent_task_id or get_current_task_id() or ""
        if parent:
            self.tm.event_bus.publish(
                parent,
                "subtask_start",
                {
                    "subtask_id": spec.subtask_id,
                    "name": spec.name,
                    "status": "running",
                    "parent_task_id": parent,
                },
            )
        parent_workspace = get_current_workspace() or Path(self.settings.artifacts_path)
        future = self._pool.submit(self._exec_one, spec, parent_workspace)
        try:
            result = future.result(timeout=self.settings.subagent_timeout_sec)
        except Exception as exc:  # timeout / worker crash
            self._request_worker_stop(future, spec)
            message = self.tm.redact(f"subtask timeout or worker error: {exc}")
            logger.warning("subtask %s aborted: %s", spec.subtask_id, message)
            result = SubTaskResult(
                subtask_id=spec.subtask_id,
                name=spec.name,
                status="failed",
                error=message,
            )
        if parent:
            if result.status == "completed":
                self.tm.event_bus.publish(
                    parent,
                    "subtask_result",
                    {
                        "subtask_id": result.subtask_id,
                        "name": result.name,
                        "status": result.status,
                        "summary": self.tm.redact(result.summary),
                        "artifacts": list(result.artifacts),
                    },
                )
            else:
                self.tm.event_bus.publish(
                    parent,
                    "subtask_failed",
                    {
                        "subtask_id": result.subtask_id,
                        "name": result.name,
                        "error": self.tm.redact(result.error or "unknown error"),
                    },
                )
        return result

    def check_face(self, spec: SubTaskSpec) -> List[str]:
        """The tool names ``spec`` would get, without running anything.

        Lets the ``spawn_subagent`` tool reject a request it cannot honor — a
        name outside the tier, or a tier member this run does not mount —
        before an LLM round or a tool call exists.
        """
        return sorted(t.name for t in self._subtask_tools(spec))

    # ── internals ──
    def _request_worker_stop(self, future: Future[SubTaskResult], spec: SubTaskSpec) -> None:
        """Request cooperative stop; running Python threads cannot be killed.

        Register the clear callback after setting the flag: a finished future
        invokes callbacks inline, so the opposite order would leak the key.
        """
        if future.cancel():
            return  # never started: nothing is running, nothing to unwind
        self.tm.request_stop(spec.subtask_id)
        future.add_done_callback(
            lambda _f: self.tm.clear_stop(spec.subtask_id)
        )

    def _subtask_tools(self, spec: SubTaskSpec) -> List[Any]:
        """The declared tier of the parent face (see :func:`resolve_tool_face`)."""
        return resolve_tool_face(self.tm.tool_face, spec.tier, spec.tools)

    def _exec_one(
        self, spec: SubTaskSpec, parent_workspace: Optional[Path] = None
    ) -> SubTaskResult:
        """Execute one subtask in its own runtime + state + simplified graph.

        Internal events are published on the subtask's own EventBus channel
        (``spec.subtask_id``) — they never reach the parent channel.
        """
        tokens = set_runtime_context(
            spec.parent_task_id,
            parent_workspace or Path(self.settings.artifacts_path),
        )
        try:
            state: AgentState = initial_agent_state(
                task_id=spec.subtask_id,
                user_input=spec.instruction,
                mode="build",
            )
            tools = self._subtask_tools(spec)
            face = [t.name for t in tools]
            schemas = [t.to_openai_schema() for t in tools]
            # Lazy import avoids graph -> nodes -> tools -> subagent_tool -> subagent.
            from .nodes import AgentRuntime

            parent_id = spec.parent_task_id or spec.subtask_id
            max_steps = self.tm.round_max_steps_for(parent_id)
            context_budget, context_budget_source = (
                self.tm.round_context_budget_for(parent_id)
            )
            context_window = self.tm.round_context_window_for(parent_id)
            changes = None
            if (
                spec.parent_task_id
                and spec.round_no > 0
                and self.changes is not None
            ):
                from ...services.changes import ChangesRecorder

                changes = ChangesRecorder(
                    self.changes,
                    spec.parent_task_id,
                    parent_workspace or Path(self.settings.artifacts_path),
                    fixed_round=spec.round_no,
                )
            pinned = self.tm.round_llm_for(parent_id)
            if pinned is not None:
                model_profile, llm = pinned
            else:
                parent_task = self.tm.get_task(parent_id)
                model_profile = self.tm.model_id_for(parent_task)
                llm = self.tm.llm_for_task_id(parent_id)
            reasoning_scope = self.tm.reasoning_scope_for(model_profile)
            runtime = AgentRuntime(
                task_id=spec.subtask_id,
                task_manager=self.tm,
                llm=llm,
                tools=tools,
                tool_schemas=schemas,
                max_steps=max_steps,
                context_budget=context_budget,
                context_budget_source=context_budget_source,
                context_window=context_window,
                parent_task_id=spec.parent_task_id,  # Issue #60: obey the parent's stop
                model_profile=model_profile,
                reasoning_scope=reasoning_scope,
                packages=self.tm.packages,
                injection_fragments=self.tm.injection_fragments,
                trace_source="subagent",
                trace_owner=parent_id,
                changes=changes,
            )
            from .graph import build_graph

            graph = build_graph(runtime)
            # Subtasks fold into the parent and are never resumed; LangGraph 1.x
            # durability has no effect without a checkpointer.
            final = graph.invoke(
                state,
                {"recursion_limit": max_steps * 4 + 10},
            )

            summary = final.get("final_answer", "") or "(no final answer)"
            producing = {t.name for t in tools if t.registers_artifact}
            paths: List[str] = []
            for s in final.get("steps", []) or []:
                for tc in s.get("tool_calls", []) or []:
                    if tc.get("tool_name") not in producing:
                        continue
                    out = tc.get("output")
                    if isinstance(out, dict) and out.get("path"):
                        paths.append(str(out["path"]))
            # De-duplicate, keep order, drop missing files.
            unique: List[str] = []
            for p in paths:
                if p not in unique:
                    unique.append(p)
            tool_count = sum(
                len(s.get("tool_calls", []) or []) for s in final.get("steps", []) or []
            )

            # A completed subtask answered without stopping or erroring; this is
            # not a task lifecycle COMPLETED state.
            graph_status = final.get("status") or ""
            stopped = bool(final.get("stop_requested"))
            answered = bool(final.get("final_answer"))
            graph_error = str(final.get("error") or "")
            completed = answered and not stopped and not graph_error
            error = ""
            if not completed:
                error = graph_error or (
                    f"subtask graph ended {graph_status}"
                    if graph_status
                    else "subtask produced no answer"
                )
            return SubTaskResult(
                subtask_id=spec.subtask_id,
                name=spec.name,
                status="completed" if completed else "failed",
                summary=summary,
                artifacts=unique,
                error=error,
                tool_calls_executed=tool_count,
                tool_face=sorted(face),
            )
        except TierError as exc:
            message = self.tm.redact(str(exc))
            logger.warning("subtask %s refused: %s", spec.subtask_id, message)
            return SubTaskResult(
                subtask_id=spec.subtask_id,
                name=spec.name,
                status="failed",
                error=message,
            )
        except Exception as exc:
            message = self.tm.redact(str(exc))
            logger.error("subtask %s crashed: %s", spec.subtask_id, message)
            return SubTaskResult(
                subtask_id=spec.subtask_id,
                name=spec.name,
                status="failed",
                error=message,
            )
        finally:
            reset_runtime_context(tokens)
