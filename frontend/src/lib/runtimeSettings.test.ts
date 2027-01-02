import { describe, expect, it } from "vitest";
import budgetVectors from "../../../backend/tests/fixtures/window_safe_budget.json";
import {
  budgetOverrideWarning,
  buildRuntimeSettingsPatch,
  compressStrategyLabel,
  effectiveBudgetLabel,
  parseContextBudgetOverride,
  parseMaxSteps,
  runtimeSourceLabel,
  shouldAdoptRuntimeSnapshot,
  windowSafeBudget,
} from "./runtimeSettings";
import type { RuntimeSettingsData } from "../types";

const ENV_SNAPSHOT: RuntimeSettingsData = {
  max_steps: 50,
  source: "env",
  context_token_budget: 64000,
  context_token_budget_override: null,
  context_token_budget_source: "env",
  context_compress_strategy: "truncate",
  context_compress_strategy_source: "env",
};

const FILE_SNAPSHOT: RuntimeSettingsData = {
  ...ENV_SNAPSHOT,
  max_steps: 23,
  source: "file",
  context_token_budget: 80000,
  context_token_budget_override: 80000,
  context_token_budget_source: "file",
  context_compress_strategy_source: "file",
};

describe("windowSafeBudget shared backend vectors", () => {
  it("matches derive_context_budget on every shared vector", () => {
    for (const vector of budgetVectors) {
      expect(windowSafeBudget(vector.window)).toBe(vector.safe);
    }
  });
});

describe("#364b runtime settings helpers", () => {
  it("accepts positive integers, including large values (no invented upper bound)", () => {
    expect(parseMaxSteps("1")).toEqual({ ok: true, value: 1 });
    expect(parseMaxSteps(" 42 ")).toEqual({ ok: true, value: 42 });
    expect(parseMaxSteps("100000")).toEqual({ ok: true, value: 100000 });
  });

  it("rejects empty, zero, negative, fractional and non-numeric values", () => {
    for (const raw of ["", "   ", "0", "-1", "1.5", "abc"]) {
      expect(parseMaxSteps(raw).ok).toBe(false);
    }
  });

  it("labels all three effective sources", () => {
    expect(runtimeSourceLabel("file")).toContain("文件");
    expect(runtimeSourceLabel("env")).toContain("环境变量");
    expect(runtimeSourceLabel("default")).toBe("默认值");
  });

  it("adopts the first snapshot and a draft re-seeded by save", () => {
    expect(shouldAdoptRuntimeSnapshot(null, "")).toBe(true);
    expect(shouldAdoptRuntimeSnapshot(15, "15")).toBe(true);
    // submit() adopts the PUT snapshot: base and draft become the same value.
    expect(shouldAdoptRuntimeSnapshot(30, "30")).toBe(true);
  });

  it("keeps any edited draft when a late snapshot arrives", () => {
    for (const draft of ["20", "", "abc", " 15 "]) {
      expect(shouldAdoptRuntimeSnapshot(15, draft)).toBe(false);
    }
  });
});

describe("#377 context budget helpers", () => {
  it("treats an empty override draft as 'no file override'", () => {
    expect(parseContextBudgetOverride("")).toEqual({ ok: true, value: null });
    expect(parseContextBudgetOverride("   ")).toEqual({ ok: true, value: null });
  });

  it("accepts positive integers and rejects zero / negative / fractional / text", () => {
    expect(parseContextBudgetOverride("64000")).toEqual({
      ok: true,
      value: 64000,
    });
    for (const raw of ["0", "-1", "1.5", "64k", "abc"]) {
      expect(parseContextBudgetOverride(raw).ok).toBe(false);
    }
  });

  it("renders the effective value with its source, never pre-filling env", () => {
    expect(effectiveBudgetLabel("env", 64000)).toBe("生效 64000（环境变量）");
    expect(effectiveBudgetLabel("default", 32000)).toBe("生效 32000（默认）");
    expect(effectiveBudgetLabel("file", 80000)).toBe("生效 80000（文件）");
    expect(effectiveBudgetLabel("model", 160000)).toBe("生效 160000（模型窗口）");
  });

  it("sends only the changed fields (max_steps save must not clear env)", () => {
    expect(
      buildRuntimeSettingsPatch(ENV_SNAPSHOT, "23", "", "truncate")
    ).toEqual({
      ok: true,
      patch: { max_steps: 23 },
    });
    expect(
      buildRuntimeSettingsPatch(ENV_SNAPSHOT, "50", "", "truncate")
    ).toEqual({
      ok: true,
      patch: {},
    });
  });

  it("sends an override when typed and null when an existing one is cleared", () => {
    expect(
      buildRuntimeSettingsPatch(ENV_SNAPSHOT, "50", "80000", "truncate")
    ).toEqual({
      ok: true,
      patch: { context_token_budget_override: 80000 },
    });
    expect(
      buildRuntimeSettingsPatch(FILE_SNAPSHOT, "23", "", "truncate")
    ).toEqual({
      ok: true,
      patch: { context_token_budget_override: null },
    });
    expect(
      buildRuntimeSettingsPatch(FILE_SNAPSHOT, "23", "80000", "truncate")
    ).toEqual({
      ok: true,
      patch: {},
    });
  });

  it("sends context_compress_strategy only when the select changed (#394)", () => {
    expect(
      buildRuntimeSettingsPatch(ENV_SNAPSHOT, "50", "", "summarize")
    ).toEqual({
      ok: true,
      patch: { context_compress_strategy: "summarize" },
    });
    expect(
      buildRuntimeSettingsPatch(FILE_SNAPSHOT, "23", "80000", "truncate")
    ).toEqual({
      ok: true,
      patch: {},
    });
    expect(
      buildRuntimeSettingsPatch(
        { ...FILE_SNAPSHOT, context_compress_strategy: "summarize" },
        "23",
        "80000",
        "truncate"
      )
    ).toEqual({
      ok: true,
      patch: { context_compress_strategy: "truncate" },
    });
  });

  it("labels both strategies readably (#394)", () => {
    expect(compressStrategyLabel("truncate")).toContain("truncate");
    expect(compressStrategyLabel("truncate")).toContain("零额外");
    expect(compressStrategyLabel("summarize")).toContain("summarize");
    expect(compressStrategyLabel("summarize")).toContain("额外调用模型");
  });

  it("reports an invalid draft instead of sending it", () => {
    const result = buildRuntimeSettingsPatch(
      ENV_SNAPSHOT,
      "50",
      "0",
      "truncate"
    );
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toContain("上下文预算");
  });
});

describe("#378 model-derived budget warnings", () => {
  it("warns only when a file override exceeds floor(window * 0.8)", () => {
    const high = {
      ...FILE_SNAPSHOT,
      context_token_budget: 500000,
      context_token_budget_override: 500000,
      context_window: 200000,
    };
    expect(budgetOverrideWarning(high)).toContain("可能超过安全预算");

    const exactlySafe = {
      ...high,
      context_token_budget: 160000,
      context_token_budget_override: 160000,
    };
    expect(budgetOverrideWarning(exactlySafe)).toBeNull();
  });

  it("never warns for model/env/default or when the window is unknown", () => {
    expect(
      budgetOverrideWarning({
        ...ENV_SNAPSHOT,
        context_token_budget_source: "model",
        context_token_budget: 160000,
        context_window: 200000,
      })
    ).toBeNull();
    expect(
      budgetOverrideWarning({
        ...FILE_SNAPSHOT,
        context_token_budget: 500000,
        context_token_budget_override: 500000,
      })
    ).toBeNull();
  });
});
