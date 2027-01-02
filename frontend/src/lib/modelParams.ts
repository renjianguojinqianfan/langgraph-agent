import type {
  ModelEntry,
  ModelParamsUpdate,
  ModelProtocol,
  Provider,
  ReasoningEffort,
} from "../types";
import { PROTOCOL_ANTHROPIC, protocolLabel } from "./modelCatalog";

export type ThinkingDraft = "inherit" | "on" | "off";
export type ReasoningDraft = "inherit" | ReasoningEffort;

export interface ModelParamDraft {
  temperature: string;
  max_tokens: string;
  context_window: string;
  thinking: ThinkingDraft;
  reasoning_effort: ReasoningDraft;
}

export type ModelParamErrors = Partial<Record<keyof ModelParamDraft, string>>;

export interface ModelParamPatchResult {
  patch: ModelParamsUpdate;
  errors: ModelParamErrors;
  changed: boolean;
}

export function draftFromEntry(entry: ModelEntry): ModelParamDraft {
  return {
    temperature: entry.temperature == null ? "" : String(entry.temperature),
    max_tokens: entry.max_tokens == null ? "" : String(entry.max_tokens),
    context_window:
      entry.context_window == null ? "" : String(entry.context_window),
    thinking: entry.thinking == null ? "inherit" : entry.thinking ? "on" : "off",
    reasoning_effort: entry.reasoning_effort ?? "inherit",
  };
}

const TEMPERATURE_LIMIT: Record<ModelProtocol, number> = {
  "openai-compatible": 2,
  anthropic: 1,
};

/** Anthropic combination rules stay server-owned so the UI shows its exact 400. */
export function modelParamPatch(
  original: ModelEntry,
  draft: ModelParamDraft,
  protocol: ModelProtocol
): ModelParamPatchResult {
  const errors: ModelParamErrors = {};
  const patch: ModelParamsUpdate = {};

  const temperatureText = draft.temperature.trim();
  let temperature: number | null = null;
  if (temperatureText !== "") {
    const parsed = Number(temperatureText);
    const limit = TEMPERATURE_LIMIT[protocol] ?? 2;
    if (!Number.isFinite(parsed)) {
      errors.temperature = "填数字，例如 0.2";
    } else if (parsed < 0 || parsed > limit) {
      errors.temperature = `${protocolLabel(protocol)} 的 temperature 范围是 0–${limit}`;
    } else {
      temperature = parsed;
    }
  }
  if (!errors.temperature && temperature !== (original.temperature ?? null)) {
    patch.temperature = temperature;
  }

  const maxTokensText = draft.max_tokens.trim();
  let maxTokens: number | null = null;
  if (maxTokensText !== "") {
    const parsed = Number(maxTokensText);
    if (!Number.isFinite(parsed) || !Number.isInteger(parsed) || parsed < 1) {
      errors.max_tokens = "填正整数，例如 4096";
    } else {
      maxTokens = parsed;
    }
  }
  if (!errors.max_tokens && maxTokens !== (original.max_tokens ?? null)) {
    patch.max_tokens = maxTokens;
  }

  const contextWindowText = draft.context_window.trim();
  let contextWindow: number | null = null;
  if (contextWindowText !== "") {
    const parsed = Number(contextWindowText);
    if (!Number.isFinite(parsed) || !Number.isInteger(parsed) || parsed < 1) {
      errors.context_window = "填正整数，例如 200000";
    } else {
      contextWindow = parsed;
    }
  }
  if (
    !errors.context_window &&
    contextWindow !== (original.context_window ?? null)
  ) {
    patch.context_window = contextWindow;
  }

  const thinking: boolean | null =
    draft.thinking === "inherit" ? null : draft.thinking === "on";
  if (thinking !== (original.thinking ?? null)) patch.thinking = thinking;

  const reasoning: ReasoningEffort | null =
    draft.reasoning_effort === "inherit" ? null : draft.reasoning_effort;
  if (reasoning !== (original.reasoning_effort ?? null)) {
    patch.reasoning_effort = reasoning;
  }

  return { patch, errors, changed: Object.keys(patch).length > 0 };
}

export function paramInheritHints(
  provider: Provider,
  protocol: ModelProtocol
): Record<"temperature" | "max_tokens" | "thinking" | "reasoning_effort", string> {
  const temperature =
    provider.temperature == null
      ? "清空后使用内置默认 0.2"
      : `清空后继承 Provider 默认 ${provider.temperature}`;
  const maxTokens =
    provider.max_tokens == null
      ? protocol === PROTOCOL_ANTHROPIC
        ? "清空后使用内置默认 4096"
        : "清空后使用内置默认"
      : `清空后继承 Provider 默认 ${provider.max_tokens}`;
  const thinking =
    provider.thinking == null
      ? "清空后继承 Provider（未设置）"
      : `清空后继承 Provider 默认（${provider.thinking ? "开" : "关"}）`;
  const reasoning =
    provider.reasoning_effort == null
      ? "清空后继承 Provider（未设置）"
      : `清空后继承 Provider 默认（${provider.reasoning_effort}）`;
  return {
    temperature,
    max_tokens: maxTokens,
    thinking,
    reasoning_effort: reasoning,
  };
}
