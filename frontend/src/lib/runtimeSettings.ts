import type { RuntimeSettingsSource } from "../types";

export const MAX_STEPS_MIN = 1;

export type ParsedMaxSteps =
  | { ok: true; value: number }
  | { ok: false; error: string };

/**
 * #364b accepts positive integers only. No upper bound: the existing env value
 * has none and the backend does not invent one.
 */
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
