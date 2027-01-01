"""AgentRuntime graph nodes for the single plan/build loop."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Protocol, cast

from ...services import plan_file
from ...services.plan_file import extract_plan, plan_hash, write_plan
from ...utils.logging import get_logger
from ..capability_packages import INJECTION_SKILLS
from ..capability_packages import (
    injection_fragments as resolve_injection_fragments,
)
from ..llm.trace import llm_call_scope, redact_structure
from ..runtime_context import (
    reset_current_round,
    set_current_round,
    workspace_root,
)
from ..tools.base import BaseTool, ToolResult
from . import inject
from .context import compress_messages, evict_tool_results
from .host import AgentHost
from .policy import DangerPolicy
from .prompts import EXECUTOR_SYSTEM, planner_system
from .state import AgentState

# Typing-only import: keep the service out of the graph's runtime import path.
if TYPE_CHECKING:
    from ...services.changes import ChangesRecorder

logger = get_logger("agent.runtime")

# Default execution mode is build; the task switch is sticky.
PLAN_MODE = "plan"
BUILD_MODE = "build"

STOP_REASON_ROUND_END = "round_end"
STOP_REASON_USER_STOP = "user_stop"
STOP_REASON_STEP_BUDGET = "step_budget"
STOP_REASONS = frozenset(
    {STOP_REASON_ROUND_END, STOP_REASON_USER_STOP, STOP_REASON_STEP_BUDGET}
)


def step_budget_closing(limit: int) -> str:
    return (
        f"未完成：本轮已达到 {limit} 步上限，尚未产出最终回答。"
        "回复「继续」可从当前进度再开一轮；如需更长任务，请调大单轮步数上限。"
    )

# A settled call must not be dispatched again by tool_node.
TERMINAL_TOOL_CALL_STATUSES = frozenset({"success", "failed", "skipped"})

DANGLING_SWEEP_TEXT = "interrupted before execution; swept at loop entry"

_TOOL_MARKUP_ONLY = re.compile(
    r"^\s*(?:</?(?:parameter|invoke|function_call|tool_call)\b[^>]*>\s*)+$",
    re.IGNORECASE,
)


def _is_tool_markup_only(text: str) -> bool:
    return bool(_TOOL_MARKUP_ONLY.fullmatch(text or ""))


def _plan_note_text(version: int) -> str:
    return plan_file.plan_note_text(version)


def _is_plan_note(message: Dict[str, Any]) -> bool:
    return message.get("role") == "assistant" and plan_file.is_plan_note(
        message.get("content")
    )


def _drop_plan_notes(messages: List[Dict[str, Any]]) -> None:
    messages[:] = [m for m in messages if not _is_plan_note(m)]


def _ensure_plan_note(messages: List[Dict[str, Any]], version: int) -> None:
    expected = _plan_note_text(version)
    notes = [m for m in messages if _is_plan_note(m)]
    if len(notes) == 1 and str(notes[0].get("content") or "") == expected:
        return
    _drop_plan_notes(messages)
    messages.append({"role": "assistant", "content": expected})


def _tool_reply_message(rec: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "role": "tool",
        "tool_call_id": rec["id"],
        "content": json.dumps(payload, ensure_ascii=False, default=str),
    }


class _RoundStrategyHost(Protocol):
    def round_context_compress_strategy_for(self, task_id: str) -> str: ...


class AgentRuntime:
    def __init__(
        self,
        task_id: str,
        task_manager: AgentHost,
        llm: Any,
        tools: List[BaseTool],
        tool_schemas: List[Dict[str, Any]],
        max_steps: int = 15,
        context_budget: Optional[int] = None,
        context_budget_source: str = "",
        context_window: Optional[int] = None,
        context_compress_strategy: Optional[str] = None,
        parent_task_id: str = "",
        model_profile: str = "",
        reasoning_scope: str = "",
        packages: Optional[frozenset[str]] = None,
        injection_fragments: Optional[frozenset[str]] = None,
        trace_source: str = "main",
        trace_owner: Optional[str] = None,
        changes: Optional["ChangesRecorder"] = None,
    ) -> None:
        self.task_id = task_id
        self.parent_task_id = parent_task_id
        self.model_profile = model_profile
        self.trace_source = trace_source
        self.trace_owner = trace_owner or task_id
        # Reasoning may only be replayed to the provider/protocol that produced it.
        self.reasoning_scope = reasoning_scope
        # A subtask watches both its own id and its parent's stop flag.
        self._stop_watch_ids = [task_id] + ([parent_task_id] if parent_task_id else [])
        self.tm = task_manager
        self.llm = llm
        # Optional so existing AgentHost test doubles remain compatible.
        self.changes = changes
        self.tools: Dict[str, BaseTool] = {t.name: t for t in tools}
        self.tool_schemas = tool_schemas
        # Reuse the declared read-only tier rather than maintaining a second list.
        from .subagent import EXPLORE_TIER, tier_face_names

        # Intersect the explore tier with tools actually mounted for this runtime.
        self._explore_names = frozenset(tier_face_names(self.tools.keys(), EXPLORE_TIER))
        self.max_steps = max_steps
        settings = self.tm.settings
        if context_budget is None:
            self.context_budget = int(settings.context_token_budget)
            self.context_budget_source = (
                "env"
                if "context_token_budget" in settings.model_fields_set
                else "default"
            )
        else:
            self.context_budget = int(context_budget)
            self.context_budget_source = context_budget_source or "file"
        self.context_window = context_window
        if context_compress_strategy is not None:
            self.context_compress_strategy = context_compress_strategy
        elif parent_task_id:
            self.context_compress_strategy = cast(
                _RoundStrategyHost, self.tm
            ).round_context_compress_strategy_for(parent_task_id)
        else:
            self.context_compress_strategy = settings.context_compress_strategy
        self.danger_policy: DangerPolicy = DangerPolicy.from_settings(settings)
        if injection_fragments is None and packages is not None:
            injection_fragments = resolve_injection_fragments(packages)
        include_skills = (
            injection_fragments is None or INJECTION_SKILLS in injection_fragments
        )
        self._planner_system: str = planner_system(
            packages,
            subagent_enabled=settings.subagent_enabled,
        )
        # Disabled packages must not advertise their prompt fragments.
        self._inject_block: str = (
            inject.build_inject_block(settings, include_skills=include_skills)
            if settings.context_inject_enabled
            else ""
        )

    @staticmethod
    def _revision(state: AgentState) -> Dict[str, Any]:
        return {
            "round": int(state.get("round_no", 1) or 1),
            "step": int(state.get("step_index", 0) or 0),
            "plan_version": int(state.get("plan_version", 0) or 0),
        }

    def _publish(
        self, event_type: str, data: Dict[str, Any], state: AgentState
    ) -> None:
        self.tm.event_bus.publish(
            self.task_id, event_type, {**data, **self._revision(state)}
        )

    def _stopped(self, state: AgentState) -> bool:
        if state.get("stop_requested"):
            return True
        if any(self.tm.is_stop_flagged(watched) for watched in self._stop_watch_ids):
            # LangGraph copies state per superstep, so manager stop flags are authoritative.
            state["stop_requested"] = True
            return True
        return False

    def _build_messages(self, state: AgentState, system: str) -> List[Dict[str, Any]]:
        settings = self.tm.settings
        messages = plan_file.strip_plan_messages(state.get("messages", []) or [])
        trace_ref = (
            str(settings.trace_path / f"{self.task_id}.jsonl") if settings.trace_enabled else ""
        )
        if settings.context_evict_enabled:
            try:
                messages, evictions = evict_tool_results(
                    messages,
                    threshold_chars=settings.context_evict_threshold_chars,
                    protect_recent=settings.context_evict_protect_recent,
                    head_chars=settings.context_evict_head_chars,
                    tail_chars=settings.context_evict_tail_chars,
                    trace_ref=trace_ref,
                )
                if evictions:
                    state["messages"] = messages
                    for ev in evictions:
                        self._publish(
                            "tool_result_evicted",
                            {"step_index": state.get("step_index", 0), **ev},
                            state,
                        )
            except Exception:
                logger.warning("tool-result eviction failed; continuing without it", exc_info=True)
        with self._llm_scope("compaction", state):
            compressed, meta = compress_messages(
                messages,
                budget=self.context_budget,
                keep_recent=settings.context_keep_recent,
                max_messages=settings.context_max_messages,
                strategy=self.context_compress_strategy,
                llm=self.llm
                if self.context_compress_strategy == "summarize"
                else None,
                summary_max_tokens=settings.context_summary_max_tokens,
                trace_ref=trace_ref,
                head_chars=settings.context_evict_head_chars,
                tail_chars=settings.context_evict_tail_chars,
                redact=self._redact,
                # A subtask summary belongs to the parent conversation.
                session_id=self.trace_owner,
            )
        state["context_tokens"] = meta["context_tokens"]
        if meta["compressed"]:
            state["messages"] = compressed
            state["compressed"] = True
            try:
                payload = {
                    "step_index": state.get("step_index", 0),
                    "dropped": meta["dropped"],
                    "band_evicted": meta["band_evicted"],
                    "converged": meta["converged"],
                    "context_tokens": meta["context_tokens"],
                    "strategy": meta["strategy"],
                    "budget": self.context_budget,
                    "budget_source": self.context_budget_source,
                    "model": getattr(self.llm, "model", ""),
                    "model_profile": self.model_profile,
                }
                if self.context_window is not None:
                    payload["context_window"] = self.context_window
                self._publish("context_compressed", payload, state)
            except Exception:
                logger.warning("failed to publish context_compressed event", exc_info=True)
        refresh_plan = state.get("round_steps", 0) <= 1 or meta["compressed"]
        if refresh_plan:
            workspace = workspace_root(settings)
            try:
                plan_text = plan_file.read_plan(workspace, self.task_id)
            except plan_file.PlanIOError as exc:
                logger.warning(
                    "plan refresh failed for %s (%s); continuing with the "
                    "round's current plan",
                    self.task_id,
                    exc,
                )
                # A transient plan lock keeps this round's plan; decode corruption still fails.
                plan_text = str(state.get("plan_text", ""))
            else:
                digest = plan_file.plan_hash(plan_text)
                if digest != state.get("plan_hash", ""):
                    state["plan_hash"] = digest
                    if plan_text.strip():
                        state["plan_version"] = int(state.get("plan_version", 0)) + 1
                state["plan_text"] = plan_text
                if plan_text.strip():
                    _ensure_plan_note(compressed, int(state.get("plan_version", 0)))
                else:
                    _drop_plan_notes(compressed)
        else:
            plan_text = str(state.get("plan_text", ""))
        plan_file.sync_plan_message(compressed, plan_text)
        state["messages"] = compressed
        history = self._request_history(compressed)
        return [{"role": "system", "content": system + self._inject_block}, *history]

    def _redact(self, text: str) -> str:
        return self.tm.redact(text)

    def _llm_scope(self, source: str, state: AgentState) -> Any:
        revision = self._revision(state)
        return llm_call_scope(
            owner_task_id=self.trace_owner,
            source=source,
            round_no=int(revision["round"]),
            step=int(revision["step"]),
            sink=self.tm.trace_sink(self.trace_owner),
            publish_summary=lambda payload: self.tm.publish_llm_call(
                self.trace_owner, {**payload, **revision}
            ),
            redact=self._redact,
        )

    def _reasoning_for_display(self, text: str) -> str:
        if not text:
            return ""
        return self.tm.redact_reasoning(text)

    def _stamp_reasoning(self, turn: Dict[str, Any], reasoning: str) -> None:
        if not reasoning:
            return
        turn["reasoning_content"] = reasoning
        turn["_reasoning_from"] = self.reasoning_scope

    def _request_history(
        self, messages: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Drop foreign-scope reasoning: DeepSeek needs its own trace; Anthropic block shape differs."""
        history: List[Dict[str, Any]] = []
        for message in messages:
            if "_reasoning_from" not in message:
                history.append(message)
                continue
            copy = dict(message)
            source = copy.pop("_reasoning_from", "")
            if source != self.reasoning_scope:
                copy.pop("reasoning_content", None)
            history.append(copy)
        return history

    def _final_answer_payload(
        self, answer: str, reasoning: str
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"answer": answer}
        display = self._reasoning_for_display(reasoning)
        if display:
            payload["reasoning"] = display
        return payload

    def _public_record(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        return {**rec, "input": self._redact_value(rec.get("input"))}

    def _redact_value(self, value: Any) -> Any:
        return redact_structure(value, self._redact)

    def agent(self, state: AgentState) -> AgentState:
        if self._stopped(state):
            state["_last_action"] = "stop"
            return state
        self._sweep_dangling_tool_calls(state)

        state["step_index"] = state.get("step_index", 0) + 1
        state["round_steps"] = state.get("round_steps", 0) + 1
        idx = state["step_index"]
        round_no = int(state.get("round_no", 1) or 1)
        step: Dict[str, Any] = {
            "index": idx,
            "round": round_no,
            "thought": "",
            "reasoning": "",
            "tool_calls": [],
            "status": "running",
        }
        state.setdefault("steps", []).append(step)

        mode = state.get("mode") or BUILD_MODE
        thought = f"Step {idx}: planning." if mode == PLAN_MODE else f"Step {idx}: acting."
        step["thought"] = thought
        self._publish(
            "step_start",
            {
                "index": idx,
                "round": round_no,
                "thought": thought,
                "model": getattr(self.llm, "model", ""),
                "model_profile": self.model_profile,
            },
            state,
        )

        system = self._planner_system if mode == PLAN_MODE else EXECUTOR_SYSTEM
        schemas = (
            [t.to_openai_schema() for t in self._tool_face(PLAN_MODE).values()]
            if mode == PLAN_MODE
            else self.tool_schemas
        )
        resp = self._complete_round(state, mode, system, schemas)
        if resp is None:
            return state
        if resp.tool_calls:
            return self._handle_tool_calls(state, step, resp)
        if mode == PLAN_MODE:
            answer, updated = self._plan_answer(state, resp.content)
        else:
            answer = (resp.content or "").strip() or "(no content)"
            updated = False
        return self._settle_final_answer(
            state,
            step,
            answer,
            resp.reasoning_content,
            drop_previous_notes=updated,
        )

    def _plan_answer(
        self, state: AgentState, content: Optional[str]
    ) -> tuple[str, bool]:
        text = content or ""
        plan_text = extract_plan(text)
        if plan_text:
            workspace = workspace_root(self.tm.settings)
            try:
                write_plan(workspace, self.task_id, plan_text)
            except ValueError as exc:
                return f"[error] {exc}", False
            state["plan_text"] = plan_text
            state["plan_hash"] = plan_hash(plan_text)
            state["plan_version"] = int(state.get("plan_version", 0)) + 1
            return _plan_note_text(state["plan_version"]), True
        if _is_tool_markup_only(text):
            return "(no content)", False
        return text.strip() or "(no content)", False

    def _complete_round(
        self,
        state: AgentState,
        mode: str,
        system: str,
        schemas: List[Dict[str, Any]],
    ) -> Optional[Any]:
        messages = self._build_messages(state, system)
        try:
            with self._llm_scope(self.trace_source, state):
                return self.llm.complete(
                    messages, tools=schemas, session_id=self.trace_owner
                )
        except Exception as exc:
            message = self._redact(str(exc))
            logger.error("agent LLM error (%s mode): %s", mode, message)
            label = "Plan" if mode == PLAN_MODE else "Build"
            state["error"] = f"{label}-mode LLM error: {message}"
            state["final_answer"] = f"[error] {message}"
            state["_last_action"] = "final_answer"
            return None

    def _settle_final_answer(
        self,
        state: AgentState,
        step: Dict[str, Any],
        answer: str,
        reasoning: Optional[str],
        *,
        drop_previous_notes: bool = False,
    ) -> AgentState:
        answer = self._redact(answer)
        state["final_answer"] = answer
        assistant_turn: Dict[str, Any] = {"role": "assistant", "content": answer}
        # Thinking providers require their own reasoning trace on the next turn.
        self._stamp_reasoning(assistant_turn, reasoning or "")
        messages = state.setdefault("messages", [])
        if drop_previous_notes:
            _drop_plan_notes(messages)
        messages.append(assistant_turn)
        step["thought"] = answer
        step["reasoning"] = reasoning or ""
        self._publish(
            "final_answer",
            self._final_answer_payload(answer, reasoning or ""),
            state,
        )
        state["_last_action"] = "final_answer"
        return state

    def _handle_tool_calls(
        self,
        state: AgentState,
        step: Dict[str, Any],
        resp: Any,
    ) -> AgentState:
        tcs: List[Dict[str, Any]] = []
        for tc in resp.tool_calls:
            name = tc.get("name", "")
            args = tc.get("arguments", {}) or {}
            block_reason = self.danger_policy.check(name, args)
            rec = {
                "id": tc.get("id") or f"call_{state['step_index']}_{len(tcs)}",
                "tool_name": name,
                "input": args,
                "output": None,
                "status": "skipped" if block_reason is not None else "pending",
                "error": block_reason or "",
            }
            if block_reason is not None:
                rec["input"] = self._redact_value(args)
            tcs.append(rec)

        state["_current_tool_calls"] = tcs
        openai_tool_calls = [
            {
                "id": r["id"],
                "type": "function",
                "function": {"name": r["tool_name"], "arguments": json.dumps(r["input"], ensure_ascii=False)},
            }
            for r in tcs
        ]
        assistant_turn: Dict[str, Any] = {
            "role": "assistant",
            "content": resp.content or "",
            "tool_calls": openai_tool_calls,
        }
        # DeepSeek rejects the next request without this trace; Anthropic uses another shape.
        self._stamp_reasoning(assistant_turn, resp.reasoning_content)
        step["reasoning"] = resp.reasoning_content or ""
        state.setdefault("messages", []).append(assistant_turn)
        for rec in tcs:
            step["tool_calls"].append(rec)
            self._publish("tool_call", self._public_record(rec), state)
            if rec["status"] == "skipped":
                self._publish("tool_result", rec, state)
                self._feed_blocked(state, rec)

        state["_last_action"] = "tool_call"
        return state

    def _tool_face(self, mode: str) -> Dict[str, BaseTool]:
        if mode == PLAN_MODE:
            return {n: t for n, t in self.tools.items() if n in self._explore_names}
        return self.tools

    def _sweep_dangling_tool_calls(self, state: AgentState) -> None:
        messages = state.get("messages") or []
        answered = {m.get("tool_call_id") for m in messages if m.get("role") == "tool"}
        by_id = {r.get("id"): r for r in self._call_records(state)}
        orphans: List[str] = []
        for i in range(len(messages) - 1, -1, -1):
            msg = messages[i]
            if msg.get("role") != "assistant":
                continue
            missing = [
                tc.get("id")
                for tc in msg.get("tool_calls") or []
                if tc.get("id") and tc.get("id") not in answered
            ]
            if not missing:
                continue
            insert_at = i + 1
            while insert_at < len(messages) and messages[insert_at].get("role") == "tool":
                insert_at += 1
            replies: List[Dict[str, Any]] = []
            for cid in missing:
                answered.add(cid)
                orphans.append(cid)
                rec = by_id.get(cid)
                if rec is not None and rec.get("status") == "pending":
                    rec["status"] = "skipped"
                    rec["error"] = DANGLING_SWEEP_TEXT
                own = str((rec or {}).get("error") or "")
                replies.append(
                    self._tool_failure_message(
                        {"id": cid, "error": own or DANGLING_SWEEP_TEXT}
                    )
                )
            messages[insert_at:insert_at] = replies
        if not orphans:
            return
        logger.info("task %s swept %d dangling tool call(s) at loop entry", self.task_id, len(orphans))


    def tool_node(self, state: AgentState) -> AgentState:
        if self._stopped(state):
            state["_last_action"] = "stop"
            return state

        tcs = state.get("_current_tool_calls", []) or []
        step = state["steps"][-1] if state.get("steps") else None
        face = self._tool_face(state.get("mode") or BUILD_MODE)

        for rec in tcs:
            # Policy refusals are already settled and must never reach dispatch.
            if rec["status"] in TERMINAL_TOOL_CALL_STATUSES:
                continue

            tool = face.get(rec["tool_name"])
            if tool is None:
                rec["status"] = "failed"
                if rec["tool_name"] in self.tools:
                    rec["error"] = (
                        f"tool not available in plan mode: {rec['tool_name']} "
                        "(planning is read-only)"
                    )
                else:
                    rec["error"] = f"unknown tool: {rec['tool_name']}"
                rec["input"] = self._redact_value(rec.get("input"))
                self._publish("tool_result", rec, state)
                self._feed_tool_failure(state, rec)
                continue

            pending: Any = None
            try:
                pending = (
                    self.changes.begin(
                        int(state.get("round_no", 1) or 1),
                        rec["tool_name"],
                        rec.get("input") or {},
                        str(rec.get("id") or ""),
                    )
                    if self.changes is not None
                    else None
                )
                round_token = set_current_round(
                    int(state.get("round_no", 1) or 1)
                )
                try:
                    result: ToolResult = tool.run(**rec["input"])
                finally:
                    reset_current_round(round_token)
            except Exception as exc:
                message = self._redact(str(exc))
                logger.error("tool %s crashed: %s", rec["tool_name"], message)
                result = ToolResult(success=False, error=message)
                if rec["tool_name"] != "shell":
                    pending = None

            if (
                pending is not None
                and self.changes is not None
                and (result.success or rec["tool_name"] == "shell")
            ):
                self.changes.commit(pending)

            rec["input"] = self._redact_value(rec.get("input"))
            rec["status"] = "success" if result.success else "failed"
            rec["output"] = self._redact_value(result.data)
            rec["error"] = self._redact(result.error or "")
            self._publish("tool_result", rec, state)

            if result.success:
                state.setdefault("messages", []).append(
                    _tool_reply_message(rec, rec["output"])
                )
            else:
                self._feed_tool_failure(state, rec)

            if (
                rec["tool_name"] == "spawn_subagent"
                and isinstance(rec["output"], dict)
                and "subtask_id" in rec["output"]
            ):
                # Only actual SubTaskResult responses become panel rows, including failures.
                state.setdefault("subtasks", []).append(dict(rec["output"]))

        state["_last_action"] = "tool_done"
        if step is not None:
            step["status"] = "done"
        return state

    def _feed_tool_reply(self, state: AgentState, rec: Dict[str, Any], payload: Dict[str, Any]) -> None:
        state.setdefault("messages", []).append(_tool_reply_message(rec, payload))

    def _tool_failure_message(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        return _tool_reply_message(
            rec, {"ok": False, "error": rec["error"] or "tool failed"}
        )

    def _feed_tool_failure(self, state: AgentState, rec: Dict[str, Any]) -> None:
        state.setdefault("messages", []).append(self._tool_failure_message(rec))

    def _feed_blocked(self, state: AgentState, rec: Dict[str, Any]) -> None:
        self._feed_tool_reply(state, rec, {"block": True, "reason": rec["error"]})

    def _call_records(self, state: AgentState) -> List[Dict[str, Any]]:
        return [
            tc
            for st in (state.get("steps") or [])
            for tc in (st.get("tool_calls") or [])
        ]

    def finish(self, state: AgentState) -> AgentState:
        existing = str(state.get("stop_reason") or "")
        if state.get("error"):
            state["status"] = "FAILED"
            reason = ""
        elif state.get("stop_requested"):
            state["status"] = "INTERRUPTED"
            reason = STOP_REASON_USER_STOP
        else:
            state["status"] = "INTERRUPTED"
            if existing == STOP_REASON_STEP_BUDGET:
                reason = STOP_REASON_STEP_BUDGET
            elif state.get("final_answer"):
                reason = STOP_REASON_ROUND_END
            elif int(state.get("round_steps", 0) or 0) >= int(self.max_steps):
                reason = STOP_REASON_STEP_BUDGET
                self._settle_step_budget(state)
            else:
                reason = ""
        state["stop_reason"] = reason
        steps = state.get("steps") or []
        if steps:
            last = steps[-1]
            same_round = last.get("round") == int(state.get("round_no", 1) or 1)
            if same_round and last.get("status") == "running":
                answered = (
                    bool(state.get("final_answer"))
                    and not state.get("error")
                    and reason != STOP_REASON_STEP_BUDGET
                )
                last["status"] = "done" if answered else "failed"
        return state

    def _settle_step_budget(self, state: AgentState) -> None:
        if state.get("stop_reason") == STOP_REASON_STEP_BUDGET and state.get(
            "final_answer"
        ):
            return
        closing = step_budget_closing(int(self.max_steps))
        state["final_answer"] = closing
        state["stop_reason"] = STOP_REASON_STEP_BUDGET
        messages = state.setdefault("messages", [])
        if not (
            messages
            and messages[-1].get("role") == "assistant"
            and messages[-1].get("content") == closing
        ):
            messages.append({"role": "assistant", "content": closing})
