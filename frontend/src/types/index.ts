// Mirrors backend/api/schemas.py field names exactly.

export type TaskStatus =
  | "PENDING"
  | "RUNNING"
  | "FAILED"
  | "INTERRUPTED";

/** #364a: why the current/latest round parked. Empty = legacy / unknown. */
export type StopReason = "round_end" | "user_stop" | "step_budget" | "";

/**
 * Sticky per-task mode (ADR 0008 decision 3): plan or build. Default build.
 * There is no COMPLETED status any more — a round ending is a "停下"
 * (INTERRUPTED) and the task can always be continued (decision 5).
 */
export type TaskMode = "plan" | "build";

/**
 * Confirmation-gate / risk-scan faces were removed in slice S4 (#138); the
 * danger hook (`backend/core/agent/policy.py`, S2) is the only guard left.
 */

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  /** #395: per-round stop cause; absent on legacy snapshots and non-closing
   * turns. The round's opening user turn anchors the value. */
  stop_reason?: StopReason;
  /** #404: explicitly selected names for this round; body stays in checkpoint. */
  skills?: string[];
}

export interface ToolCallRecord {
  id: string;
  tool_name: string;
  input: Record<string, any>;
  output: any;
  status: string; // pending | success | failed | skipped
  error?: string | null;
}

export interface StepRecord {
  index: number;
  /** 1-based conversation round this step belongs to (#265). Required: the
   * backend refuses a record without it (ADR 0013 decision 1). */
  round: number;
  thought: string;
  tool_calls: ToolCallRecord[];
  status: string; // pending | running | done | failed
  /** D-38: the model's reasoning for this step, already redacted/truncated by
   * the service. Absent on records written before the field existed and on
   * non-thinking models — the block must not render then (D-40). */
  reasoning?: string;
}

/** One file in the task workspace (C5). */
export interface WorkspaceFile {
  path: string;
  size: number;
}

/** Text preview payload; `truncated` means only the first 200 KB are present. */
export interface FilePreview {
  path: string;
  content: string;
  size: number;
  truncated: boolean;
}

// --- #343/#400: per-round write/edit/shell captured changes ---

/** ``write``/``edit`` never delete; ``deleted`` comes from shell deletion or a
 * captured path missing at round-end finalize. */
export type ChangeStatus = "added" | "modified" | "deleted";

/** One file's net change in a round, as listed by the changes API. */
export interface ChangeFileEntry {
  index: number;
  /** Task-relative POSIX path; never an absolute workspace path. */
  path: string;
  display: string;
  status: ChangeStatus;
  added: number;
  deleted: number;
  binary: boolean;
  oversized: boolean;
}

export interface ChangesSummary {
  round: number;
  total: number;
  truncated: boolean;
  added: number;
  deleted: number;
  files: ChangeFileEntry[];
}

/** One unified-diff hunk; every line carries its leading `` ``/``+``/``-``. */
export interface DiffHunk {
  oldStart: number;
  oldLines: number;
  newStart: number;
  newLines: number;
  lines: string[];
}

export interface ChangeDetail {
  path: string;
  status: ChangeStatus;
  added: number;
  deleted: number;
  binary: boolean;
  oversized: boolean;
  /** Diff timed out and degraded to one whole-file replacement. */
  coarse: boolean;
  /** Rendered lines were capped at 2000. */
  truncated: boolean;
  hunks: DiffHunk[];
}

/** One flattened diff line used by the unified view. */
export interface DiffRow {
  kind: "context" | "add" | "delete";
  oldLine: number | null;
  newLine: number | null;
  text: string;
}

/** One side-by-side row (deletion/addition runs are paired index-wise). */
export interface SplitRow {
  kind: "context" | "add" | "delete" | "change";
  oldLine: number | null;
  newLine: number | null;
  oldText: string | null;
  newText: string | null;
}

/** One discoverable skill from ``GET /api/skills`` (#345). No path travels. */
export interface SkillInfo {
  name: string;
  description: string;
  /** Discovery layer: ``home`` or ``workspace``. */
  layer: string;
}

export interface Task {
  id: string;
  title: string;
  user_input: string;
  /** Absolute directory this task reads/writes (ADR 0010). */
  workspace: string;
  /** Model entry id in the v2 catalog (#243); empty means the global default. */
  model: string;
  status: TaskStatus;
  mode: TaskMode;
  steps: StepRecord[];
  /** Plan file version; the text lives in the workspace (C6). */
  plan_version: number;
  plan_hash?: string;
  /** User/assistant text turns across every round of the conversation. */
  conversation: ChatTurn[];
  final_answer: string;
  /** Latest round's park cause; absent on old snapshots. */
  stop_reason?: StopReason;
  error?: string | null;
  created_at: string;
  updated_at: string;
  subtasks?: SubTask[]; // P1: sub-agent results
}

// --- P1 item 2: sub-agent ---

/** 子任务快照：权威是 REST 的 `Task.subtasks`；父频道的三条 `subtask_*` 事件
 * （#70 裁定 A 恢复，生产者在 spawn 路径）同时进前端 reducer 做实时态——插入
 * 等待→运行、回传摘要与产物、失败置态（见 store/reduceTask.ts），不只进 Trace。 */
export interface SubTask {
  subtask_id: string;
  name: string;
  status: string; // pending | running | completed | failed
  summary: string;
  artifacts: string[];
  error?: string | null;
}

// --- P2 item 1: MCP server diagnostics (GET /api/mcp/servers) ---

export interface McpServerInfo {
  name: string;
  transport: string; // stdio (implemented) | http (reserved)
  status: "connected" | "error" | "disabled";
  tools_count: number;
  error?: string | null;
}

// --- P1 item 5: auth ---

export interface AuthTokenResponse {
  token: string;
  expires_at: string;
  ok: boolean;
}

export interface CreateTaskRequest {
  title?: string;
  input: string;
  mode?: TaskMode;
  /** Page-supplied directory (`?dir=`); absent -> backend launch directory. */
  workspace?: string;
  /** Model entry id; absent -> the global default. The create face takes an
   * entry id only — a catalog-outside model is added to the catalog first
   * (D-34; the `{provider, model}` double form exists on the switch face). */
  model?: string;
  /** #404: inject these skills before the original text for this round only. */
  skills?: string[];
}

// --- M1/M2: model profiles ---

export type ModelKeySource = "pasted" | "env" | "none";

/** Provider protocol (D-34/D-35). Both values are implemented as of #298:
 * `openai-compatible` (chat/completions) and `anthropic` (Messages,
 * non-streaming). Two limits remain server-enforced: model discovery supports
 * only OpenAI-compatible, and Anthropic rejects an enabled `thinking` /
 * non-empty `reasoning_effort` at the write face (readable 400;
 * `thinking=false` is allowed). */
export type ModelProtocol = "openai-compatible" | "anthropic";

export type ReasoningEffort = "low" | "medium" | "high";

/** D-36 sampling fields (null / absent = not configured). A model entry
 * overrides its provider's defaults; with neither set the client falls back to
 * its documented defaults (temperature 0.2, Anthropic max_tokens 4096). */
export interface ModelParamFields {
  temperature?: number | null;
  max_tokens?: number | null;
  thinking?: boolean | null;
  reasoning_effort?: ReasoningEffort | null;
}

/** Partial entry-parameter write: an omitted field is unchanged; an explicit
 * null clears a D-36 override (back to the provider default) or the context
 * window (back to unknown). */
export interface ModelParamsUpdate {
  temperature?: number | null;
  max_tokens?: number | null;
  thinking?: boolean | null;
  reasoning_effort?: ReasoningEffort | null;
  /** #376 / 362a: real context window in tokens; null = unknown. */
  context_window?: number | null;
}

/** One API host (D-34): several model entries share its address / key /
 * protocol. Only key_set / key_source ever leave the backend. */
export interface Provider extends ModelParamFields {
  id: string;
  name: string;
  protocol: ModelProtocol;
  base_url: string;
  api_key_env: string;
  preset: boolean;
  key_set: boolean;
  key_source: ModelKeySource;
}

export interface ProvidersData {
  providers: Provider[];
  default: string;
}

/** One selectable model entry under a provider (`Task.model` stores its id).
 * The D-36 fields are the entry's raw overrides (null = inherit provider). */
export interface ModelEntry extends ModelParamFields {
  id: string;
  provider_id: string;
  model: string;
  name: string;
  /** #376 / 362a: real context window in tokens; null / absent = unknown. */
  context_window?: number | null;
}

/** One candidate from `POST /api/providers/{id}/models/discover` (preview,
 * never persisted); `added` means it is already in the catalog. */
export interface DiscoverCandidate {
  model: string;
  name: string;
  added: boolean;
}

/** One candidate from the read-only draft discovery (`POST /providers/discover`,
 * #352/#353). A draft has no catalog yet, so there is no `added` flag. */
export interface DraftModelCandidate {
  model: string;
  name: string;
}

/** One model created atomically with its provider (#352). */
export interface ProviderModelDraft {
  model: string;
  name?: string;
}

/** Draft discovery body (#352): no provider id and nothing persisted. The form
 * key wins; a blank one falls back to the named environment variable. */
export interface ProviderDiscoverRequest {
  protocol: ModelProtocol;
  base_url: string;
  api_key_env: string;
  key: string;
}

export interface ProviderCreateRequest {
  id: string;
  name: string;
  protocol: ModelProtocol;
  base_url: string;
  api_key_env: string;
  /** Write-only: never echoed back. */
  key: string;
  /** Optional catalog created in the same transaction; omitted = no models. */
  models?: ProviderModelDraft[];
}

export interface ProviderUpdateRequest {
  name?: string;
  protocol?: ModelProtocol;
  base_url?: string;
  api_key_env?: string;
  /** Write-only; an empty string clears the pasted key. */
  key?: string;
}

// --- #364b / #362b: global runtime settings (data/runtime.json) ---

/** Where the effective global max_steps came from. */
export type RuntimeSettingsSource = "file" | "env" | "default";

/**
 * Where the effective context budget came from (#362b). The unified enum
 * includes `model` for 362c; 362b emits only `file` / `env` / `default`
 * (never `model`).
 */
export type ContextBudgetSource = "file" | "env" | "model" | "default";

/** #394: the context compression strategy saved in runtime settings. */
export type ContextCompressStrategy = "truncate" | "summarize";

export interface RuntimeSettingsData {
  max_steps: number;
  source: RuntimeSettingsSource;
  /** Effective context budget (the same integer as the compression event). */
  context_token_budget: number;
  /** File-layer override only; env/default stay null (#362b). */
  context_token_budget_override: number | null;
  context_token_budget_source: ContextBudgetSource;
  /** Default model's real window in tokens (#362c); absent = unknown. */
  context_window?: number | null;
  /** Effective compression strategy (#394); default stays truncate. */
  context_compress_strategy: ContextCompressStrategy;
  context_compress_strategy_source: RuntimeSettingsSource;
}

/** PUT /api/runtime-settings: omitted keys keep their stored values. */
export interface RuntimeSettingsPatch {
  max_steps?: number;
  context_token_budget_override?: number | null;
  context_compress_strategy?: ContextCompressStrategy;
}

// --- #67 P4-2: plugin packages / presets (data/plugins.json) ---

/** One fixed preset: its package membership. The id is server-authoritative
 * (currently `minimal` / `research` / `full`); overrides layer on top. */
export interface PluginPresetInfo {
  id: string;
  packages: string[];
}

/** One capability package: the tools it contributes and its side effects. */
export interface PluginPackageInfo {
  id: string;
  tools: string[];
  connects_mcp: boolean;
  affects_subagent_face: boolean;
}

/** The persisted configuration: a preset plus explicit per-package overrides
 * (`true` = force on, `false` = force off, absent = follow the preset). */
export interface PluginConfigured {
  preset: string;
  overrides: Record<string, boolean>;
  /** Additive backend field: whether data/plugins.json exists at all
   * (false = defaults, nothing saved yet). Optional for older responses. */
  exists?: boolean;
}

/** What the running backend actually assembled (GET /plugins active face). */
export interface PluginActive extends PluginConfigured {
  packages: string[];
  tools: string[];
}

export interface PluginsData {
  presets: PluginPresetInfo[];
  packages: PluginPackageInfo[];
  saved: PluginConfigured;
  active: PluginActive;
  /** True when saved ≠ active: the file/CLI change needs a backend restart. */
  restart_required: boolean;
}

/** PUT /plugins body: only explicit overrides travel; "follow preset" is
 * expressed by omitting the package id. */
export interface PluginsSaveRequest {
  preset: string;
  overrides: Record<string, boolean>;
}

export interface ApiResponse<T = any> {
  code: number;
  data: T;
  message: string;
}

/**
 * SSE 事件词汇表。现役清单的唯一权威是 `docs/architecture.md` §3.4 的事件表，
 * 与 `hooks/useSSE.ts` 的订阅表 `EVENT_TYPES` 逐条相同（漏一条 = 前端静默收不到），
 * 由 `scripts/check-sse-event-registry.mjs` 机械断言。
 * `trace_end` 是唯一多出来的成员：`TraceRecorder.close()` 把它直写进 trace JSONL、
 * 从不进 EventBus，所以 trace 回放面要认它，而 SSE 订阅表里没有它。
 * `subtask_start` / `subtask_result` / `subtask_failed` 随 #70 裁定 A 回到词汇表
 * （#56 删入口 B 时退役，spawn 路径补回生产者后重发在父频道上）。
 */
export type SSEventType =
  | "task_created"
  | "step_start"
  | "tool_call"
  | "tool_result"
  | "context_compressed" // P0: {step_index, dropped, band_evicted, converged, context_tokens, strategy, budget, budget_source}
  | "final_answer"
  | "task_failed"
  | "task_interrupted"
  | "task_resumed" // P3 / #139: {task_id, status}（续跑或多轮续说）
  | "tool_result_evicted" // T1.4: {tool_call_id, tool_name, original_chars, step_index}
  | "subtask_start" // #70-A: {subtask_id, name, status, parent_task_id}（父频道）
  | "subtask_result" // #70-A: {subtask_id, name, status, summary, artifacts}（父频道）
  | "subtask_failed" // #70-A: {subtask_id, name, error}（父频道）
  | "llm_call" // S7: {call_id, status, summary, task_id, attempts}（轻量摘要）
  | "trace_end" // 仅 trace 回放面（见上方说明）
  | "heartbeat";

/**
 * One SSE frame. The wire carries only a string `type` and an unvalidated JSON
 * `data`, so the payload stays `any`: a full per-type discriminated union is
 * #104's line of work (publish-point AST enumeration). The confirm-face named
 * members that used to live here were retired with the gate in #138.
 */
export interface SSEvent {
  type: SSEventType;
  data: any;
  ts?: number;
}

// --- P1: trace replay / live markers ---

/** Payload of the ``context_compressed`` event. */
export interface ContextCompressedData {
  step_index: number;
  dropped: number;
  /** Absent on events persisted before the in-band squeeze (#49). */
  band_evicted?: number;
  /** False when the squeeze ran out of what it may give way and the context is still
   * oversized. Absent on events persisted before #49's A′ role gate. */
  converged?: boolean;
  context_tokens: number;
  strategy: string;
  /** Effective round budget (#362b); absent on older events. */
  budget?: number;
  /** Same enum as GET `context_token_budget_source`; absent on older events. */
  budget_source?: ContextBudgetSource;
  /** Model window behind a model-derived budget (#362c); absent when unknown. */
  context_window?: number | null;
  /** Model used for the summary (M1 / ADR 0010); absent on older events. */
  model?: string;
  model_profile?: string;
}

export type TraceMarkerType = "context_compressed";

/** Live marker rendered in the task flow (Conversation). */
export interface TraceMarker {
  type: TraceMarkerType;
  ts?: number;
  data: ContextCompressedData;
}

/** #85：`compressed=true` 现在可在 `dropped=0` 时仅靠带内挤压成立——
 *  两个计数必须分开说，否则视图会显示「上下文已压缩：丢弃 0 条」而把真实工作（带内挤压）藏起来。 */
export function compressFaceParts(d: { dropped?: number; band_evicted?: number }): string {
  const parts: string[] = [];
  if (d.dropped) parts.push(`丢弃 ${d.dropped} 条早期消息`);
  if (d.band_evicted) parts.push(`带内 ${d.band_evicted} 条换成便签`);
  return parts.length ? parts.join("、") : "带内无可再挤";
}
