"""Typed host surface shared by agent nodes and test doubles (ADR 0013 / #330).

Kept separate from ``task_manager`` because that module imports the nodes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Protocol

from ...api.schemas import Task
from ...config import Settings
from ...services.event_bus import EventBus
from ..llm.client import LLMClient
from ..tools.base import BaseTool


@dataclass(frozen=True)
class RoundSettings:
    model_id: str
    llm: LLMClient
    max_steps: int
    context_budget: int
    context_budget_source: str
    context_window: int | None
    context_compress_strategy: str


class AgentHost(Protocol):
    """What an :class:`~backend.core.agent.nodes.AgentRuntime` may read."""

    settings: Settings
    event_bus: EventBus

    def is_stop_flagged(self, task_id: str) -> bool:
        """The authoritative stop signal, polled at every node entry."""
        ...

    def redact(self, text: str) -> str:
        """Strip known keys before text reaches state / SSE / trace."""
        ...

    def redact_reasoning(self, text: str) -> str:
        """The redacted, bounded display copy of a reasoning trace."""
        ...

    def trace_sink(
        self, task_id: str
    ) -> Optional[Callable[[str, Dict[str, Any]], bool]]:
        """Append a log-only model-call record to the task's existing trace."""
        ...

    def publish_llm_call(self, task_id: str, payload: Dict[str, Any]) -> None:
        """Publish the lightweight model-call summary on the task's SSE channel."""
        ...


class SubAgentHost(AgentHost, Protocol):
    """The wider surface a subtask executor needs from the same host."""

    packages: frozenset[str]
    injection_fragments: frozenset[str]

    @property
    def tool_face(self) -> List[BaseTool]:
        """The mounted tool instances (a subtask narrows this by tier)."""
        ...

    def request_stop(self, task_id: str) -> None:
        """Set the stop flag for a run that has no teardown of its own."""
        ...

    def clear_stop(self, task_id: str) -> None:
        """Clear a flag set by :meth:`request_stop`."""
        ...

    def round_settings_for(self, task_id: str) -> RoundSettings:
        """Frozen settings of the active round, or resolved current settings."""
        ...

    def get_task(self, task_id: str) -> Optional[Task]:
        """The live task record, or None when it does not exist."""
        ...

    def model_id_for(self, task: Optional[Task]) -> str:
        """The model entry id a task runs with."""
        ...

    def llm_for_task_id(self, task_id: str) -> LLMClient:
        """The client for a task's configured model."""
        ...

    def reasoning_scope_for(self, model_id: Optional[str]) -> str:
        """Provider+protocol identity used for reasoning replay (D-39)."""
        ...
