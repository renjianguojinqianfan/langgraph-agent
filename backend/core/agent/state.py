"""AgentState schema shared by the LangGraph nodes."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, TypedDict


class AgentState(TypedDict, total=False):
    task_id: str
    mode: Literal["plan", "build"]
    messages: List[Dict[str, Any]]
    plan_text: str
    plan_version: int
    plan_hash: str
    steps: List[Dict[str, Any]]
    status: Literal["RUNNING", "INTERRUPTED", "FAILED"]
    stop_requested: bool

    round_no: int
    step_index: int
    round_steps: int
    final_answer: str
    stop_reason: str
    skill_injections: List[Dict[str, Any]]
    error: str
    compressed: bool
    context_tokens: int
    _last_action: str
    _current_tool_calls: List[Dict[str, Any]]

    subtasks: List[Dict[str, Any]]


def initial_agent_state(
    *,
    task_id: str,
    user_input: str,
    mode: Literal["plan", "build"] = "build",
    round_no: int = 1,
    plan_text: str = "",
    plan_version: int = 0,
    plan_hash: str = "",
) -> AgentState:
    return {
        "task_id": task_id,
        "mode": mode,
        "messages": [{"role": "user", "content": user_input}],
        "plan_text": plan_text,
        "plan_version": plan_version,
        "plan_hash": plan_hash,
        "steps": [],
        "status": "RUNNING",
        "stop_requested": False,
        "round_no": round_no,
        "step_index": 0,
        "round_steps": 0,
        "final_answer": "",
        "skill_injections": [],
        "error": "",
        "_last_action": "",
        "_current_tool_calls": [],
        "subtasks": [],
    }
