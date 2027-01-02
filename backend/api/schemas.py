"""Pydantic models — the single source of truth for API / persistence schema.

Frontend ``src/types/index.ts`` mirrors these field names exactly.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator


class TaskStatus(str, Enum):
    """Task lifecycle (ADR 0008 decision 5).

    Three loop states: RUNNING (跑着) / INTERRUPTED (停下，等你说话) / FAILED
    (出错). ``PENDING`` is only the instant between ``create_task()`` writing
    the record and the worker flipping it to RUNNING.

    There is deliberately **no COMPLETED**: a round ends when no tool call
    comes back, and that is the same "停下" as a human stop — the task can
    always be continued. A record still carrying the retired value is not
    mapped: it is refused as an unsupported format (ADR 0013 decision 1).
    """

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    FAILED = "FAILED"
    INTERRUPTED = "INTERRUPTED"


class TaskMode(str, Enum):
    """Sticky per-task mode (ADR 0008 decision 3): plan or build."""

    PLAN = "plan"
    BUILD = "build"




class ToolCallRecord(BaseModel):
    id: str
    tool_name: str
    #: Object always: the provider adapters fold a non-object payload to ``{}``
    #: at the write face, so a stored non-object is a pre-contract record and
    #: is refused on load (ADR 0013 decision 1) instead of wrapped.
    input: Dict[str, Any] = Field(default_factory=dict)
    output: Any = None
    status: Literal["pending", "success", "failed", "skipped"] = "pending"
    error: Optional[str] = None


class StepRecord(BaseModel):
    index: int
    #: 1-based conversation round this step belongs to (#265). Required: the
    #: agent node writes it for every step, and a record without it predates
    #: the field (refused on load, ADR 0013 decision 1).
    round: int = Field(ge=1)
    thought: str = ""
    #: D-38: the model's reasoning for this step. Persisted only after
    #: `TaskManager.redact_reasoning` (known keys stripped, max 8000 chars);
    #: the raw trace stays in `state.messages` for the next protocol turn.
    reasoning: str = ""
    tool_calls: List[ToolCallRecord] = Field(default_factory=list)
    status: Literal["pending", "running", "done", "failed"] = "pending"


# ── P1 item 2: sub-agent ──
class SubTask(BaseModel):
    subtask_id: str
    name: str
    status: Literal["pending", "running", "completed", "failed"] = "pending"
    summary: str = ""
    artifacts: List[str] = Field(default_factory=list)
    error: Optional[str] = None


# ── P2 item 1: MCP server diagnostics ──
class McpServerInfo(BaseModel):
    name: str
    transport: str = "stdio"  # stdio (implemented) | http (reserved)
    status: Literal["connected", "error", "disabled", "closed"] = "disabled"
    tools_count: int = 0
    error: Optional[str] = None


class ChatTurn(BaseModel):
    """One user/assistant text turn, persisted for the conversation view.

    Tool traffic stays out of here: it already lives in ``Task.steps``. Only
    what a person would read as the conversation is kept.
    """

    role: str  # user | assistant
    content: str = ""
    #: #395: why the round that owns this turn parked: ``round_end`` /
    #: ``user_stop`` / ``step_budget``. The round's opening user turn anchors
    #: the round-level value (it exists even when the round has no answer);
    #: the closing assistant turn repeats it when one was written. Empty for
    #: legacy records, FAILED rounds, and non-closing turns.
    stop_reason: str = ""
    #: #404: explicitly selected skill names for this round only; the injected
    #: body belongs to checkpoint history, never to the conversation record.
    skills: List[str] = Field(default_factory=list)


class Task(BaseModel):
    id: str
    title: str = ""
    user_input: str = ""
    #: Absolute, normalized directory the task reads/writes (ADR 0010 decision
    #: 1). Required: a record without one predates the field and is refused on
    #: load — the old ``data/artifacts`` backfill is gone (ADR 0013 decision 1).
    workspace: str = Field(min_length=1)
    #: Model profile id; empty -> the global default (ADR 0010 decision 7).
    model: str = ""
    status: TaskStatus = TaskStatus.PENDING
    #: Sticky mode (ADR 0008 decision 3): default build, user switches explicitly.
    mode: TaskMode = TaskMode.BUILD
    steps: List[StepRecord] = Field(default_factory=list)
    #: Plan file state (the text lives in ``<workspace>/.qianfan/plans/``).
    plan_version: int = 0
    plan_hash: str = ""
    #: User/assistant text turns across every round of the conversation. A task
    #: opens with its user turn, so every current record carries at least one;
    #: an empty ledger is a pre-#265 record and is refused on load.
    conversation: List[ChatTurn] = Field(min_length=1)
    final_answer: str = ""
    #: #364a: why the latest round parked. Empty for old records / unknown.
    stop_reason: str = ""
    error: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""
    subtasks: List[SubTask] = Field(default_factory=list)  # P1 item 2

    def adopt(self, candidate: "Task") -> None:
        """Replace every field from a persisted candidate, keeping identity.

        Used after an atomic batch write so live object references see the
        durable record without being swapped for a new instance.
        """
        for name in type(self).model_fields:
            setattr(self, name, getattr(candidate, name))


# ── Request bodies ──
class CreateTaskRequest(BaseModel):
    title: Optional[str] = None
    input: str
    mode: TaskMode = TaskMode.BUILD
    #: Page-supplied directory; absent -> the backend's launch directory.
    workspace: Optional[str] = None
    #: Model profile id; absent -> the global default.
    model: Optional[str] = None
    #: #404: names selected in the composer, in injection order (one round).
    skills: List[str] = Field(default_factory=list)


class UpdateModeRequest(BaseModel):
    mode: TaskMode


class UpdatePlanRequest(BaseModel):
    """The whole plan as Markdown; the server writes the plan file."""

    text: str


class TaskModelRequest(BaseModel):
    """Model switch payload (D-34).

    ``{model: <entry-id>}`` keeps the pre-P2-3 shape; ``{provider, model}``
    names a raw model under that provider and its catalog entry is created on
    demand (source ``manual``). Both forms are required to carry ``model``.
    """

    model: Optional[str] = None
    provider: Optional[str] = None

    @model_validator(mode="after")
    def _require_model(self) -> "TaskModelRequest":
        if not (self.model or "").strip():
            raise ValueError("`model` is required")
        return self


class ProviderModelCreateRequest(BaseModel):
    model: str
    name: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    thinking: Optional[bool] = None
    reasoning_effort: Optional[str] = None
    #: #376 / 362a: the model's real context window in tokens; None = unknown.
    context_window: Optional[int] = None


class ProviderCreateRequest(BaseModel):
    """A provider card (D-34). `key` is write-only: no response echoes it.

    D-36: the four sampling fields are provider-level defaults; a model entry
    may override them. All are optional (None = client default).

    #352: an optional model draft list creates the provider and its catalog in
    one transaction; a failure on any entry leaves nothing behind.
    """

    id: str
    name: str = ""
    protocol: str = "openai-compatible"
    base_url: str
    api_key_env: str = "LLM_API_KEY"
    key: str = ""
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    thinking: Optional[bool] = None
    reasoning_effort: Optional[str] = None
    models: Optional[List[ProviderModelCreateRequest]] = None


class ProviderDiscoverRequest(BaseModel):
    """Read-only draft discovery (#352): nothing is persisted.

    The form `key` wins; a blank one falls back to the named environment
    variable. A blank key in both places sends no Authorization header.
    """

    protocol: str = "openai-compatible"
    base_url: str
    api_key_env: str = "LLM_API_KEY"
    key: str = ""


class ProviderUpdateRequest(BaseModel):
    """Partial provider edit; `id` is immutable and therefore not a field."""

    name: Optional[str] = None
    protocol: Optional[str] = None
    base_url: Optional[str] = None
    api_key_env: Optional[str] = None
    key: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    thinking: Optional[bool] = None
    reasoning_effort: Optional[str] = None


class ProviderModelUpdateRequest(BaseModel):
    """Partial entry edit (D-36 + optional context window); `id` /
    `provider_id` / `source` are immutable."""

    model: Optional[str] = None
    name: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    thinking: Optional[bool] = None
    reasoning_effort: Optional[str] = None
    context_window: Optional[int] = None


class SendMessageRequest(BaseModel):
    input: str
    #: #404: only this continuation round; omitted/empty keeps legacy input.
    skills: List[str] = Field(default_factory=list)


class AuthTokenRequest(BaseModel):
    token: str


class ServerStopRequest(BaseModel):
    """POST /api/server/stop body: the caller's view of this backend's identity.

    Required on purpose: a stop request without an instance id cannot be
    matched against the single-instance record and must be refused, not
    defaulted to "whatever is running" (#332 S5).
    """

    instance: str


class AuthTokenResponse(BaseModel):
    token: str = ""
    expires_at: str = ""
    ok: bool = True


# ── #364b / #362b: global runtime settings ──
class RuntimeSettingsUpdateRequest(BaseModel):
    """PUT /api/runtime-settings body. Partial updates are explicit.

    Omitted fields keep their stored values. ``max_steps`` keeps #364b's
    ``Field(ge=1)`` 422 path and may not be explicit null; the new
    ``context_token_budget_override`` accepts null (clear) and is validated by
    the store for positive integers, so a bad value is 400 per §5.2.1.
    #394 adds ``context_compress_strategy`` (``truncate`` | ``summarize``);
    null is rejected like ``max_steps`` because there is always an effective
    strategy (default ``truncate``).
    """

    max_steps: Optional[int] = Field(default=None, ge=1)
    context_token_budget_override: Optional[int] = Field(default=None, strict=True)
    context_compress_strategy: Optional[str] = None

    @field_validator("context_compress_strategy")
    @classmethod
    def _check_compress_strategy(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in ("truncate", "summarize"):
            raise ValueError(
                "context_compress_strategy 必须是 truncate 或 summarize"
            )
        return value

    @model_validator(mode="after")
    def _check_partial_update(self) -> "RuntimeSettingsUpdateRequest":
        if not self.model_fields_set:
            raise ValueError(
                "至少提供 max_steps、context_token_budget_override 或 "
                "context_compress_strategy"
            )
        if "max_steps" in self.model_fields_set and self.max_steps is None:
            raise ValueError("max_steps 只能省略，不能为 null")
        if (
            "context_compress_strategy" in self.model_fields_set
            and self.context_compress_strategy is None
        ):
            raise ValueError("context_compress_strategy 只能省略，不能为 null")
        return self


# ── #67 P4-2: capability packages / presets ──
class PluginsUpdateRequest(BaseModel):
    """PUT /api/plugins body: a full preset + per-package overrides.

    Overrides are strict booleans (a JSON string "true" is a 422, not a silent
    coercion); unknown preset / package ids are rejected by the route against the
    static manifest before anything is written.
    """

    preset: str
    overrides: Dict[str, StrictBool] = Field(default_factory=dict)


# ── Unified response envelope ──
class ApiResponse(BaseModel):
    code: int = 0
    data: Any = None
    message: str = "ok"
