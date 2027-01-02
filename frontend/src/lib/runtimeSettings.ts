import type {
  ContextBudgetSource,
  ContextCompressStrategy,
  RuntimeSettingsData,
  RuntimeSettingsPatch,
  RuntimeSettingsSource,
} from "../types";

export const MAX_STEPS_MIN = 1;
export const CONTEXT_BUDGET_MIN = 1;

export type ParsedMaxSteps =
  | { ok: true; value: number }
  | { ok: false; error: string };

export type ParsedContextBudget =
  | { ok: true; value: number | null }
  | { ok: false; error: string };

export function parseMaxSteps(raw: string): ParsedMaxSteps {
  const text = raw.trim();
  if (!text) return { ok: false, error: "请输入每轮步数上限。" };
  if (!/^\d+$/.test(text)) {
    return { ok: false, error: "每轮步数上限必须是正整数。" };
  }
  const value = Number(text);
  if (!Number.isSafeInteger(value) || value < MAX_STEPS_MIN) {
    return { ok: false, error: `每轮步数上限必须 >= ${MAX_STEPS_MIN}。` };
  }
  return { ok: true, value };
}

export function parseContextBudgetOverride(raw: string): ParsedContextBudget {
  const text = raw.trim();
  if (!text) return { ok: true, value: null };
  if (!/^\d+$/.test(text)) {
    return { ok: false, error: "上下文预算必须是正整数，或留空。" };
  }
  const value = Number(text);
  if (!Number.isSafeInteger(value) || value < CONTEXT_BUDGET_MIN) {
    return {
      ok: false,
      error: `上下文预算必须 >= ${CONTEXT_BUDGET_MIN}，或留空。`,
    };
  }
  return { ok: true, value };
}

export function budgetSourceLabel(source: ContextBudgetSource): string {
  switch (source) {
    case "file":
      return "文件";
    case "env":
      return "环境变量";
    case "model":
      return "模型窗口";
    default:
      return "默认";
  }
}

export function effectiveBudgetLabel(
  source: ContextBudgetSource,
  budget: number
): string {
  return `生效 ${budget}（${budgetSourceLabel(source)}）`;
}

export function windowSafeBudget(window: number): number {
  return Math.max(1, Math.floor((window * 4) / 5));
}

/** File override above safe budget warns without clamping. */
export function exceedsWindowSafeBudget(
  budget: number,
  source: ContextBudgetSource,
  window: number | null | undefined
): boolean {
  return (
    source === "file" &&
    window != null &&
    window > 0 &&
    budget > windowSafeBudget(window)
  );
}

export function budgetOverrideWarning(
  data: RuntimeSettingsData
): string | null {
  const override = data.context_token_budget_override;
  const window = data.context_window;
  if (
    override === null ||
    window == null ||
    !exceedsWindowSafeBudget(
      override,
      data.context_token_budget_source,
      window
    )
  ) {
    return null;
  }
  return `显式 override ${override} 高于按当前模型窗口推导的安全预算 ${windowSafeBudget(
    window
  )}，可能超过安全预算；不会自动截断。`;
}

export type RuntimePatchResult =
  | { ok: true; patch: RuntimeSettingsPatch }
  | { ok: false; error: string };

export function buildRuntimeSettingsPatch(
  data: RuntimeSettingsData,
  maxStepsDraft: string,
  budgetDraft: string,
  strategyDraft: ContextCompressStrategy
): RuntimePatchResult {
  const maxSteps = parseMaxSteps(maxStepsDraft);
  if (!maxSteps.ok) return maxSteps;
  const budget = parseContextBudgetOverride(budgetDraft);
  if (!budget.ok) return budget;

  const patch: RuntimeSettingsPatch = {};
  if (maxSteps.value !== data.max_steps) {
    patch.max_steps = maxSteps.value;
  }
  if (budget.value !== data.context_token_budget_override) {
    patch.context_token_budget_override = budget.value;
  }
  if (strategyDraft !== data.context_compress_strategy) {
    patch.context_compress_strategy = strategyDraft;
  }
  return { ok: true, patch };
}

export function compressStrategyLabel(strategy: ContextCompressStrategy): string {
  return strategy === "summarize"
    ? "摘要（summarize，额外调用模型）"
    : "截断（truncate，零额外模型调用）";
}

export function shouldAdoptRuntimeSnapshot(
  adopted: string | number | null,
  draft: string
): boolean {
  return adopted === null || draft === String(adopted);
}

export function runtimeSourceLabel(source: RuntimeSettingsSource): string {
  switch (source) {
    case "file":
      return "文件（data/runtime.json）";
    case "env":
      return "环境变量 / Settings";
    default:
      return "默认值";
  }
}
