"""Compile the single-loop LangGraph StateGraph.

The topology is agent -> (finish | tool) -> (agent | finish). Routers are named
functions with Literal return annotations because LangGraph 1.x derives branch
topology from those annotations, including routers returned by a factory.
"""

from __future__ import annotations

from typing import Any, Callable, Literal

from langgraph.graph import END, START, StateGraph

from .nodes import AgentRuntime
from .state import AgentState


def _after_agent(s: AgentState) -> Literal["finish", "tool"]:
    if s.get("stop_requested") or s.get("error"):
        return "finish"
    if s.get("_last_action") == "final_answer":
        return "finish"
    return "tool"


def _tool_router(
    runtime: AgentRuntime,
) -> Callable[[AgentState], Literal["finish", "agent"]]:
    """Bind runtime into a named Literal-annotated router for LangGraph topology inference.

    The runtime is captured so the per-round step budget is read at routing time.
    """

    def _after_tool(s: AgentState) -> Literal["finish", "agent"]:
        if s.get("stop_requested"):
            return "finish"
        if s.get("round_steps", 0) >= runtime.max_steps:
            return "finish"
        return "agent"

    return _after_tool


def build_graph(runtime: AgentRuntime, checkpointer: Any | None = None):
    """Compile the agent graph, optionally mounting checkpoint persistence by thread_id."""
    g = StateGraph(AgentState)

    g.add_node("agent", runtime.agent)
    g.add_node("tool", runtime.tool_node)
    g.add_node("finish", runtime.finish)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", _after_agent)
    g.add_conditional_edges("tool", _tool_router(runtime))
    g.add_edge("finish", END)
    return g.compile(checkpointer=checkpointer)
