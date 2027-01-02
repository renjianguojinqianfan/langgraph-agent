// Mirrors backend/api/schemas.py field names exactly.

export type TaskStatus =
  | "PENDING"
  | "RUNNING"
  | "FAILED"
  | "INTERRUPTED";

export type StopReason = "round_end" | "user_stop" | "step_budget" | "";

export type TaskMode = "plan" | "build";

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  stop_reason?: StopReason;
  skills?: string[];
}

export type ToolCallStatus = "pending" | "success" | "failed" | "skipped";

export interface ToolCallRecord {
  id: string;
  tool_name: string;
  input: Record<string, any>;
  output: any;
  status: ToolCallStatus;
  error?: string | null;
}

export type StepStatus = "pending" | "running" | "done" | "failed";

export interface StepRecord {
  index: number;
  /** Required: the backend rejects steps without a round. */
  round: number;
  thought: string;
  tool_calls: ToolCallRecord[];
  status: StepStatus;
  reasoning?: string;
}

export interface WorkspaceFile {
  path: string;
  size: number;
}

export interface FilePreview {
  path: string;
  content: string;
  size: number;
  truncated: boolean;
}

export type ChangeStatus = "added" | "modified" | "deleted";

export interface ChangeFileEntry {
  index: number;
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
  coarse: boolean;
  truncated: boolean;
  hunks: DiffHunk[];
}

export interface DiffRow {
  kind: "context" | "add" | "delete";
  oldLine: number | null;
  newLine: number | null;
  text: string;
}

export interface SplitRow {
  kind: "context" | "add" | "delete" | "change";
  oldLine: number | null;
  newLine: number | null;
  oldText: string | null;
  newText: string | null;
}

export interface SkillInfo {
  name: string;
  description: string;
  layer: string;
}

export interface Task {
  id: string;
  title: string;
  user_input: string;
  workspace: string;
  model: string;
  status: TaskStatus;
  mode: TaskMode;
  steps: StepRecord[];
  plan_version: number;
  plan_hash?: string;
  conversation: ChatTurn[];
  final_answer: string;
  stop_reason?: StopReason;
  error?: string | null;
  created_at: string;
  updated_at: string;
  subtasks?: SubTask[];
}

export type SubTaskStatus = "pending" | "running" | "completed" | "failed";

export interface SubTask {
  subtask_id: string;
  name: string;
  status: SubTaskStatus;
  summary: string;
  artifacts: string[];
  error?: string | null;
}

export interface McpServerInfo {
  name: string;
  transport: string;
  status: "connected" | "error" | "disabled";
  tools_count: number;
  error?: string | null;
}

export interface AuthTokenResponse {
  token: string;
  expires_at: string;
  ok: boolean;
}

export interface CreateTaskRequest {
  title?: string;
  input: string;
  mode?: TaskMode;
  workspace?: string;
  model?: string;
  skills?: string[];
}

export type ModelKeySource = "pasted" | "env" | "none";

/** Discovery is OpenAI-compatible only; Anthropic rejects thinking/reasoning_effort. */
export type ModelProtocol = "openai-compatible" | "anthropic";

export type ReasoningEffort = "low" | "medium" | "high";

export interface ModelParamFields {
  temperature?: number | null;
  max_tokens?: number | null;
  thinking?: boolean | null;
  reasoning_effort?: ReasoningEffort | null;
}

export interface ModelParamsUpdate {
  temperature?: number | null;
  max_tokens?: number | null;
  thinking?: boolean | null;
  reasoning_effort?: ReasoningEffort | null;
  context_window?: number | null;
}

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

export interface ModelEntry extends ModelParamFields {
  id: string;
  provider_id: string;
  model: string;
  name: string;
  context_window?: number | null;
}

export interface DiscoverCandidate {
  model: string;
  name: string;
  added: boolean;
}

export interface DraftModelCandidate {
  model: string;
  name: string;
}

export interface ProviderModelDraft {
  model: string;
  name?: string;
}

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
  key: string;
  models?: ProviderModelDraft[];
}

export interface ProviderUpdateRequest {
  name?: string;
  protocol?: ModelProtocol;
  base_url?: string;
  api_key_env?: string;
  key?: string;
}

export type RuntimeSettingsSource = "file" | "env" | "default";

export type ContextBudgetSource = "file" | "env" | "model" | "default";

export type ContextCompressStrategy = "truncate" | "summarize";

export interface RuntimeSettingsData {
  max_steps: number;
  source: RuntimeSettingsSource;
  context_token_budget: number;
  context_token_budget_override: number | null;
  context_token_budget_source: ContextBudgetSource;
  context_window?: number | null;
  context_compress_strategy: ContextCompressStrategy;
  context_compress_strategy_source: RuntimeSettingsSource;
}

export interface RuntimeSettingsPatch {
  max_steps?: number;
  context_token_budget_override?: number | null;
  context_compress_strategy?: ContextCompressStrategy;
}

export interface PluginPresetInfo {
  id: string;
  packages: string[];
}

export interface PluginPackageInfo {
  id: string;
  tools: string[];
  connects_mcp: boolean;
  affects_subagent_face: boolean;
}

export interface PluginConfigured {
  preset: string;
  overrides: Record<string, boolean>;
  exists?: boolean;
}

export interface PluginActive extends PluginConfigured {
  packages: string[];
  tools: string[];
}

export interface PluginsData {
  presets: PluginPresetInfo[];
  packages: PluginPackageInfo[];
  saved: PluginConfigured;
  active: PluginActive;
  restart_required: boolean;
}

export interface PluginsSaveRequest {
  preset: string;
  overrides: Record<string, boolean>;
}

export interface ApiResponse<T = any> {
  code: number;
  data: T;
  message: string;
}

/** Union = EVENT_TYPES plus trace-only `trace_end` (replay-only); enforced by SSE guards. */
export type SSEventType =
  | "task_created"
  | "step_start"
  | "tool_call"
  | "tool_result"
  | "context_compressed"
  | "final_answer"
  | "task_failed"
  | "task_interrupted"
  | "task_resumed"
  | "tool_result_evicted"
  | "subtask_start"
  | "subtask_result"
  | "subtask_failed"
  | "llm_call"
  | "trace_end"
  | "heartbeat";

export interface SSEvent {
  type: SSEventType;
  data: any;
  ts?: number;
}

/** Optional fields tolerate events persisted before those fields existed. */
export interface ContextCompressedData {
  step_index: number;
  dropped: number;
  band_evicted?: number;
  converged?: boolean;
  context_tokens: number;
  strategy: string;
  budget?: number;
  budget_source?: ContextBudgetSource;
  context_window?: number | null;
  model?: string;
  model_profile?: string;
}

export type TraceMarkerType = "context_compressed";

export interface TraceMarker {
  type: TraceMarkerType;
  ts?: number;
  data: ContextCompressedData;
}

export function compressFaceParts(d: { dropped?: number; band_evicted?: number }): string {
  const parts: string[] = [];
  if (d.dropped) parts.push(`丢弃 ${d.dropped} 条早期消息`);
  if (d.band_evicted) parts.push(`带内 ${d.band_evicted} 条换成便签`);
  return parts.length ? parts.join("、") : "带内无可再挤";
}
