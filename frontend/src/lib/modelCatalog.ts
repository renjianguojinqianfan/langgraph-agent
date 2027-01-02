import { BACKEND_UNREACHABLE } from "./copy";
import type {
  DiscoverCandidate,
  DraftModelCandidate,
  ModelEntry,
  ModelKeySource,
  ModelProtocol,
  Provider,
  ProviderModelDraft,
} from "../types";

export interface ProviderGroup {
  provider: Provider;
  models: ModelEntry[];
}

export function groupByProvider(
  providers: readonly Provider[],
  models: readonly ModelEntry[]
): ProviderGroup[] {
  const grouped = new Map<string, ModelEntry[]>();
  for (const entry of models) {
    const bucket = grouped.get(entry.provider_id);
    if (bucket) bucket.push(entry);
    else grouped.set(entry.provider_id, [entry]);
  }
  return providers.map((provider) => ({
    provider,
    models: grouped.get(provider.id) ?? [],
  }));
}

export function findEntry(
  models: readonly ModelEntry[],
  id: string
): ModelEntry | undefined {
  return models.find((entry) => entry.id === id);
}

export function hasEntry(models: readonly ModelEntry[], id: string): boolean {
  return findEntry(models, id) !== undefined;
}

export function findEntryByModel(
  models: readonly ModelEntry[],
  providerId: string,
  model: string
): ModelEntry | undefined {
  const cleaned = model.trim();
  return models.find(
    (entry) => entry.provider_id === providerId && entry.model === cleaned
  );
}

export function entryProviderId(
  models: readonly ModelEntry[],
  id: string
): string {
  return findEntry(models, id)?.provider_id ?? "";
}

export function modelLabel(models: readonly ModelEntry[], id: string): string {
  if (!id) return "默认";
  return findEntry(models, id)?.name || id;
}

export function selectedModelId(
  hasTask: boolean,
  taskModel: string,
  draftModel: string,
  defaultId: string
): string {
  return (hasTask ? taskModel : draftModel) || defaultId;
}

export const PROTOCOL_OPENAI: ModelProtocol = "openai-compatible";
export const PROTOCOL_ANTHROPIC: ModelProtocol = "anthropic";

/** Discovery is OpenAI-compatible only; Anthropic rejects thinking/reasoning_effort. */
export const PROTOCOL_OPTIONS: ReadonlyArray<{
  value: ModelProtocol;
  label: string;
  hint: string;
}> = [
  {
    value: PROTOCOL_OPENAI,
    label: "OpenAI Chat Completions",
    hint: "OpenAI 兼容接口（/chat/completions）",
  },
  {
    value: PROTOCOL_ANTHROPIC,
    label: "Anthropic 原生（非流式）",
    hint: "Anthropic Messages 协议（非流式）；模型目录发现暂不支持；thinking / reasoning_effort 对 Anthropic 暂不支持",
  },
];

export function isModelProtocol(value: string): value is ModelProtocol {
  return value === PROTOCOL_OPENAI || value === PROTOCOL_ANTHROPIC;
}

export function protocolLabel(protocol: string): string {
  return protocolLabelMap[protocol] ?? protocol;
}

const protocolLabelMap: Record<string, string> = {
  [PROTOCOL_OPENAI]: "OpenAI Chat Completions",
  [PROTOCOL_ANTHROPIC]: "Anthropic 原生",
};

export const KEY_SOURCE_LABEL: Record<ModelKeySource, string> = {
  pasted: "粘贴",
  env: "环境变量",
  none: "无",
};

export function providerLabel(provider: Pick<Provider, "id" | "name">): string {
  const name = provider.name.trim();
  if (!name || name === provider.id) return provider.id;
  return `${name}（${provider.id}）`;
}

export function keyStateText(
  provider: Pick<Provider, "key_set" | "key_source">
): string {
  return provider.key_set
    ? `已设（${KEY_SOURCE_LABEL[provider.key_source] ?? provider.key_source}）`
    : "未设";
}

export interface ProviderDefaultAction {
  entryId: string | null;
  isDefault: boolean;
  disabledReason: string;
}

export function providerDefaultAction(
  models: readonly ModelEntry[],
  defaultId: string
): ProviderDefaultAction {
  if (models.length === 0) {
    return { entryId: null, isDefault: false, disabledReason: "先给这个 Provider 添加模型" };
  }
  if (models.some((entry) => entry.id === defaultId)) {
    return { entryId: null, isDefault: true, disabledReason: "已是默认模型" };
  }
  return { entryId: models[0].id, isDefault: false, disabledReason: "" };
}

export interface ModelSelectGroup {
  providerId: string;
  providerName: string;
  models: ModelEntry[];
}

export function selectGroups(
  providers: readonly Provider[],
  models: readonly ModelEntry[]
): ModelSelectGroup[] {
  return groupByProvider(providers, models)
    .filter((group) => group.models.length > 0)
    .map((group) => ({
      providerId: group.provider.id,
      providerName: group.provider.name || group.provider.id,
      models: group.models,
    }));
}

export interface ProviderFormValues {
  id: string;
  name: string;
  protocol: ModelProtocol;
  base_url: string;
  api_key_env: string;
}

export type ProviderFormErrors = Partial<
  Record<"id" | "base_url" | "api_key_env", string>
>;

export const PROVIDER_ID_PATTERN = /^[a-z][a-z0-9_-]*$/;
const ENV_NAME_PATTERN = /^[A-Za-z_][A-Za-z0-9_]*$/;
const HTTP_URL_PATTERN = /^https?:\/\/\S+$/i;

export interface ProviderFormOptions {
  editing: boolean;
  existingIds: readonly string[];
}

export function validateProviderForm(
  values: ProviderFormValues,
  options: ProviderFormOptions
): ProviderFormErrors {
  const errors: ProviderFormErrors = {};
  if (!options.editing) {
    const id = values.id.trim();
    if (!id) errors.id = "Provider ID 必填";
    else if (!PROVIDER_ID_PATTERN.test(id)) {
      errors.id = "ID 需以小写字母开头，只含小写字母、数字、- 和 _";
    } else if (options.existingIds.includes(id)) {
      errors.id = "这个 ID 已被占用，换一个";
    }
  }
  const baseUrl = values.base_url.trim();
  if (!baseUrl) errors.base_url = "API 地址必填";
  else if (!HTTP_URL_PATTERN.test(baseUrl)) {
    errors.base_url = "地址需以 http:// 或 https:// 开头";
  }
  const env = values.api_key_env.trim();
  if (!env) errors.api_key_env = "环境变量名必填（没有可填 LLM_API_KEY）";
  else if (!ENV_NAME_PATTERN.test(env)) {
    errors.api_key_env = "需是合法的环境变量名，例如 LLM_API_KEY";
  }
  return errors;
}

export function firstFormError(errors: ProviderFormErrors): string {
  return errors.id ?? errors.base_url ?? errors.api_key_env ?? "";
}

export function providerUpdateBody(
  original: Pick<Provider, "protocol">,
  values: ProviderFormValues
): {
  name: string;
  base_url: string;
  api_key_env: string;
  protocol?: ModelProtocol;
  key?: string;
} {
  const body: {
    name: string;
    base_url: string;
    api_key_env: string;
    protocol?: ModelProtocol;
    key?: string;
  } = {
    name: values.name.trim(),
    base_url: values.base_url.trim(),
    api_key_env: values.api_key_env.trim() || "LLM_API_KEY",
  };
  if (values.protocol !== original.protocol) body.protocol = values.protocol;
  return body;
}

export const OPENCODE_GO_TEMPLATE: ProviderFormValues = {
  id: "opencode-go",
  name: "OpenCode Go",
  protocol: PROTOCOL_OPENAI,
  base_url: "https://opencode.ai/inference/go/openai/v1",
  api_key_env: "OPENCODE_API_KEY",
};

export function templateAvailable(
  id: string,
  providers: readonly Pick<Provider, "id">[]
): boolean {
  return !providers.some((provider) => provider.id === id);
}

export function manualModelError(
  model: string,
  existing: readonly ModelEntry[]
): string {
  const cleaned = model.trim();
  if (!cleaned) return "模型 ID 必填";
  if (existing.some((entry) => entry.model === cleaned)) {
    return "该模型已在目录中";
  }
  return "";
}

export function customModelError(providerId: string, model: string): string {
  if (!providerId) return "先选择一个 Provider";
  if (!model.trim()) return "填入目录外的模型 ID";
  return "";
}

export function initialDiscoverySelection(
  candidates: readonly DiscoverCandidate[]
): string[] {
  return candidates.filter((candidate) => !candidate.added).map((candidate) => candidate.model);
}

export function toggleDiscoveryPick(
  picked: readonly string[],
  model: string
): string[] {
  return picked.includes(model)
    ? picked.filter((candidate) => candidate !== model)
    : [...picked, model];
}

export function pickableCandidates(
  candidates: readonly DiscoverCandidate[],
  picked: readonly string[]
): DiscoverCandidate[] {
  const chosen = new Set(picked);
  return candidates.filter(
    (candidate) => !candidate.added && chosen.has(candidate.model)
  );
}

export function discoveryBlockedReason(protocol: string): string {
  return protocol === PROTOCOL_ANTHROPIC
    ? "Anthropic 协议暂不支持自动获取模型目录（当前仅 OpenAI 兼容支持）；请手动添加模型 ID。"
    : "";
}

export function bulkDraftSelection(
  candidates: readonly DraftModelCandidate[],
  mode: "all" | "none"
): string[] {
  return mode === "all" ? candidates.map((candidate) => candidate.model) : [];
}

export function filterDraftCandidates(
  candidates: readonly DraftModelCandidate[],
  query: string
): DraftModelCandidate[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [...candidates];
  return candidates.filter(
    (candidate) =>
      candidate.model.toLowerCase().includes(needle) ||
      candidate.name.toLowerCase().includes(needle)
  );
}

export function manualDraftModelError(
  model: string,
  candidates: readonly DraftModelCandidate[],
  manual: readonly ProviderModelDraft[]
): string {
  const cleaned = model.trim();
  if (!cleaned) return "模型 ID 必填";
  if (candidates.some((candidate) => candidate.model === cleaned)) {
    return "该模型已在候选列表中，勾选即可";
  }
  if (manual.some((row) => row.model === cleaned)) return "该模型已添加";
  return "";
}

export function draftProviderModels(
  candidates: readonly DraftModelCandidate[],
  picked: readonly string[],
  manual: readonly ProviderModelDraft[]
): ProviderModelDraft[] {
  const chosen = new Set(picked);
  const seen = new Set<string>();
  const models: ProviderModelDraft[] = [];
  for (const candidate of candidates) {
    if (!chosen.has(candidate.model) || seen.has(candidate.model)) continue;
    seen.add(candidate.model);
    const name = candidate.name.trim();
    models.push(
      name && name !== candidate.model
        ? { model: candidate.model, name }
        : { model: candidate.model }
    );
  }
  for (const row of manual) {
    const model = row.model.trim();
    if (!model || seen.has(model)) continue;
    seen.add(model);
    const name = (row.name ?? "").trim();
    models.push(name && name !== model ? { model, name } : { model });
  }
  return models;
}

export function discoveryFailureNote(detail: string): string {
  const reason = detail.trim() || "无法连接后台；确认服务在运行后再试。";
  return `${reason}也可以手动添加模型 ID。`;
}

export function modelSwitchSuccess(running: boolean): string {
  return running ? "下一轮生效" : "已切换";
}

export function modelSwitchFailure(detail: string): string {
  const reason = detail.trim() || "操作失败";
  return `切换失败：${reason}；确认 Provider 地址、Key 与协议后重试。`;
}

export function providerDeleteFailure(status: number, detail: string): string {
  const reason = detail.trim();
  if (status === 0) return `删除 Provider 失败：${BACKEND_UNREACHABLE}`;
  if (status === 401) {
    return `删除 Provider 失败：${reason || "登录已失效"}；重新登录后再试。`;
  }
  if (status === 404) return "Provider 不存在；刷新设置页后再试。";
  if (status === 409) {
    return `${reason || "删除被拒绝"}；该 Provider 下是最后一个模型，或凭据文件不可写；按原因处理后重试。`;
  }
  return `删除 Provider 失败：${reason || "服务返回错误，稍后重试"}`;
}

export function modelDeleteFailure(status: number, detail: string): string {
  const reason = detail.trim();
  if (status === 0) return `删除模型失败：${BACKEND_UNREACHABLE}`;
  if (status === 401) {
    return `删除模型失败：${reason || "登录已失效"}；重新登录后再试。`;
  }
  if (status === 404) return `${reason || "模型不存在"}；刷新设置页后再试。`;
  if (status === 409) {
    return `${reason || "删除被拒绝"}；目录至少要保留一个模型，先给别的 Provider 添加模型。`;
  }
  return `删除模型失败：${reason || "服务返回错误，稍后重试"}`;
}
