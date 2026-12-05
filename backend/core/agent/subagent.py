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

# ── capability tiers (issue #56) ─────────────────────────────────────────────
#
# A tier is a *name set*, and the face a subtask actually gets is that set
# intersected with the tools really mounted. Everything outside the tiers is
# unreachable by construction: ``shell``, MCP tools and ``spawn_subagent`` itself.
#
# A gated member on this face would be unreachable-in-practice rather than
# refused (the gate is gone, #138), so the member list stays confined to the
# declared, non-dangerous tiers; ``test_qa_p1_subagent`` holds it to that rather
# than this comment.
EXPLORE_TIER = "explore"
EXECUTE_TIER = "execute"

#: Tier -> tool names. ``execute`` is ``explore`` plus the sandbox writes, and
#: derives from it so the two can never drift apart.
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

#: What a subtask gets when it does not ask for a tier. Keeps the shipped
#: "subtask writes its report to disk" behaviour working.
DEFAULT_TIER = EXECUTE_TIER


class TierError(ValueError):
    """Unknown tier, or a ``tools`` narrowing that this run cannot honor.

    Two shapes of the same refusal (#74): a name outside the tier, and a tier
    member that is not mounted in this run.
    """


def tier_names(tier: str) -> List[str]:
    """The declared members of ``tier``; :class:`TierError` on a bad name."""
    try:
        return TOOL_TIERS[tier]
    except KeyError:
        raise TierError(
            f"unknown tier {tier!r} (expected one of {sorted(TOOL_TIERS)})"
        ) from None


def tier_face_names(tool_names: Any, tier: str) -> List[str]:
    """Tier members ∩ actually-loaded tool names, sorted.

    Module-level on purpose: the refusal messages in :func:`resolve_tool_face`
    and the tests that pin the tiers both read this one list, so the two can
    never disagree about what a subtask can narrow to.
    """
    loaded = set(tool_names)
    return sorted(name for name in tier_names(tier) if name in loaded)


def resolve_tool_face(
    tools: List[Any],
    tier: str = DEFAULT_TIER,
    subset: Optional[List[str]] = None,
) -> List[Any]:
    """The tool instances one subtask may use.

    ``tier`` selects the declared capability tier; ``subset`` (the
    ``spawn_subagent`` ``tools`` argument) may only **narrow** it. Every name
    the model hands in is checked, and both ways of not being narrowable are
    refused with a reason rather than silently dropped (#74): a name outside
    the tier, and a tier member that is not mounted in this run. A silent drop
    would read as success to the parent — the subtask would go out with a
    narrowed-to-nothing face and still fold back ``completed``.

    Both refusals end with the same list, and it is the tier's mounted face
    (``tier_face_names(loaded, tier)``) — the names the model can actually
    narrow to on its next try. The declared tier membership stays out of the
    message on purpose (#94): listing it tells the model to narrow to a name
    this run cannot mount, so the first refusal costs it a second round trip.
    """
    members = set(tier_names(tier))
    if subset is not None:
        loaded = {t.name for t in tools}
        # One list built once and interpolated into both refusal messages, so the
        # two reasons can never drift into two different promises (#94).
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
        #: #343 review fix: the parent's round-change store. A subtask is not an
        #: independent Task, so its write/edit is recorded on the parent using
        #: the round that triggered the spawn. ``None`` keeps direct/unit
        #: constructions working without capture.
        self.changes = changes
        self._pool = ThreadPoolExecutor(
            max_workers=max(1, int(settings.subagent_max_concurrency))
        )

    # ── public entry points ──
    def run_subtask(self, spec: SubTaskSpec) -> SubTaskResult:
        """Run one subtask on the pool, bounded by ``subagent_timeout_sec``.

        The pool is what gives the wall-clock bound (a hung subtask must not
        wedge the parent's worker thread) and what makes
        ``subagent_max_concurrency`` mean anything; ``_exec_one`` re-seats the
        parent task id on the pool thread so its writes still land on the
        parent's task context. Over the bound the fold
        also asks the worker to stop, so the slot comes back at the next node
        entry instead of at ``max_steps``: the LLM call already in flight still
        finishes, and a tool batch runs only if ``tool_node`` had already passed
        its entry check (it polls once, not per call). As narrow as cooperative
        cancellation gets — see :meth:`_request_worker_stop`.

        Summary events (#70 ruling A, restoring what #56 retired with entry B):
        with a known parent channel, ``subtask_start`` is published here before
        the submit and exactly one terminal event (``subtask_result`` /
        ``subtask_failed``) after the fold — all on the parent's own thread,
        which is also where the timeout fold happens, so a worker that finishes
        late can never double-publish. A parent-less direct call (no
        ``parent_task_id`` and no seated contextvar) publishes nothing.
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
        # Pool threads start with a fresh context: carry the parent's workspace
        # across the submit so the subtask writes where the parent lives.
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
        """Ask an already-running worker to unwind at its next node boundary.

        ``cancel()`` returns False exactly when the work started (or landed),
        and a running thread cannot be killed — so the only lever left is the
        manager's authoritative stop flag, which :meth:`AgentRuntime._stopped`
        polls at every node entry (``_stop_watch_ids`` holds this subtask's own
        id first). Without it the folded-away worker keeps spending LLM rounds
        and holding a ``subagent_max_concurrency`` slot until ``max_steps`` runs
        out, writing into the parent's ledger the whole time.

        Nothing else ever pops a subtask-keyed flag (a subtask has no
        ``_active_states`` entry, hence no run teardown), so the clear rides on
        the future's done callback — registered *after* the write, because
        ``add_done_callback`` fires inline for a finished future and the other
        order would pop before setting and leak the key. The pop is by key and
        unconditional, which is safe exactly as long as subtask ids are unique
        per live run; ``spawn_subagent`` mints a fresh ``uuid4`` per call.
        """
        if future.cancel():
            return  # never started: nothing is running, nothing to unwind
        # The manager owns the authoritative flag; subtasks are not its public
        # lifecycle records, so they go through the narrow request/clear seam
        # rather than reaching into ``_stop_flags`` (#330).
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
        # P1-B / W1: the pool thread starts with a *fresh* context, so both the
        # parent task id and the parent workspace must be re-seated. Since #56 every path crosses the pool, spawn_subagent
        # included — which is why that tool hands the spec an explicit parent id
        # instead of relying on inheritance.
        tokens = set_runtime_context(
            spec.parent_task_id,
            parent_workspace or Path(self.settings.artifacts_path),
        )
        try:
            state: AgentState = initial_agent_state(
                task_id=spec.subtask_id,
                user_input=spec.instruction,
                # A subtask has no mode switch: it always runs the build face
                # over its declared tier (ADR 0008 decision 7 keeps sub-agents on
                # the same tiers; plan mode simply never gets spawn_subagent).
                mode="build",
            )
            tools = self._subtask_tools(spec)
            face = [t.name for t in tools]
            schemas = [t.to_openai_schema() for t in tools]
            # Lazy imports: `nodes`/`graph` are part of a pre-existing import
            # cycle (graph -> nodes -> tools -> subagent_tool -> subagent), so
            # module-level imports here would dead-lock when ``backend.main``
            # is imported first (the uvicorn entry point).
            from .nodes import AgentRuntime

            parent_id = spec.parent_task_id or spec.subtask_id
            # #364b: this is the parent round's frozen value, not a live read;
            # a mid-round global save cannot change this subtask's budget.
            max_steps = self.tm.round_max_steps_for(parent_id)
            # #362b: same rule for the context budget — inherit the parent
            # round's (effective value, source), never the live store.
            context_budget, context_budget_source = (
                self.tm.round_context_budget_for(parent_id)
            )
            context_window = self.tm.round_context_window_for(parent_id)
            # #343 review fix: a spawned subtask edits the parent's workspace
            # but is not an independent Task — its successful write/edit lands
            # on the parent task and the parent round (spec §5.1). Without a
            # parent link or a round there is no attribution, so no capture.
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
            # The parent's round owns the model: a switch made while the parent
            # is running must not leak into a child spawned by that round.
            pinned = self.tm.round_llm_for(parent_id)
            if pinned is not None:
                model_profile, llm = pinned
            else:
                parent_task = self.tm.get_task(parent_id)
                model_profile = self.tm.model_id_for(parent_task)
                llm = self.tm.llm_for_task_id(parent_id)
            # D-39: the child shares the parent round's model, so it also
            # shares that model's reasoning-compatibility scope.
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
                # D-56 (#67): a subtask inherits the parent's enabled packages
                # and injection fragments, so its tool face, prompt text and
                # skills injection stay in step with the parent (real managers
                # always expose both attributes).
                packages=self.tm.packages,
                injection_fragments=self.tm.injection_fragments,
                trace_source="subagent",
                trace_owner=parent_id,
                changes=changes,
            )
            from .graph import build_graph

            graph = build_graph(runtime)
            # The loop spends two nodes per cycle (agent → tool); lift the default
            # recursion limit (25) so deep subtasks honor the effective budget.
            #
            # No checkpointer here, and deliberately no ``durability=`` either
            # (langgraph 1.x): subtasks are never resumed — they fold into the
            # parent's ``subtasks`` summary — and 1.x warns that durability has
            # no effect when no checkpointer is present.
            final = graph.invoke(
                state,
                {"recursion_limit": max_steps * 4 + 10},
            )

            summary = final.get("final_answer", "") or "(no final answer)"
            # Collect the products of the subtask: only the tools on its face
            # that declare ``registers_artifact`` produced a file, so a ``read``
            # the subtask did on an existing file is not handed to the parent as
            # a product (#72 — product = what the task wrote).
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

            # Propagate the subtask graph's outcome: a subtask whose graph ends
            # with an error (e.g. an LLM error) must fold back as failed with
            # the real cause, not as a silent "completed" carrying an empty
            # summary. Since #139 the graph no longer has a COMPLETED status —
            # every round parks — so "completed" here means: this subtask
            # answered and was not stopped or errored.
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
            # A refusal the face can never honor (bad tier, out-of-tier name,
            # unmounted tier member) never started a run: no LLM call, no tool,
            # no side effect.
            message = self.tm.redact(str(exc))
            logger.warning("subtask %s refused: %s", spec.subtask_id, message)
            return SubTaskResult(
                subtask_id=spec.subtask_id,
                name=spec.name,
                status="failed",
                error=message,
            )
        except Exception as exc:  # pragma: no cover - defensive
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
