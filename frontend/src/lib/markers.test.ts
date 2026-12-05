import { describe, expect, it } from "vitest";
import { StepRecord, TraceMarker } from "../types";
import { compressMarkerText, groupMarkers } from "./markers";

function marker(stepIndex: number, dropped = 1): TraceMarker {
  return {
    type: "context_compressed",
    data: {
      step_index: stepIndex,
      dropped,
      context_tokens: 100,
      strategy: "truncate",
    },
  };
}

function step(index: number, round = 1): StepRecord {
  return {
    index,
    round,
    thought: "",
    tool_calls: [],
    status: "done",
  };
}

describe("groupMarkers", () => {
  it("按步骤认领标记，同一步可有多条", () => {
    const groups = groupMarkers(
      [marker(2), marker(1), marker(2, 3)],
      [step(1, 1), step(2, 2)]
    );
    expect(groups.byStep.get(1)).toHaveLength(1);
    expect(groups.byStep.get(2)?.map((m) => m.data.dropped)).toEqual([1, 3]);
    expect(groups.loose).toEqual([]);
  });

  it("找不到所属步骤的标记不猜轮次，归为 loose", () => {
    const groups = groupMarkers([marker(9)], [step(1, 1)]);
    expect(groups.byStep.size).toBe(0);
    expect(groups.loose).toHaveLength(1);
  });

  it("旧记录步骤（无 round）仍然认领自己的标记", () => {
    const groups = groupMarkers([marker(3)], [step(3)]);
    expect(groups.byStep.get(3)).toHaveLength(1);
    expect(groups.loose).toEqual([]);
  });
});

describe("#377 compress marker face", () => {
  it("shows the round budget plus the post-compression estimate", () => {
    const text = compressMarkerText({
      step_index: 1,
      dropped: 3,
      band_evicted: 2,
      context_tokens: 2934,
      strategy: "truncate",
      budget: 64000,
      budget_source: "env",
    });
    expect(text).toContain("预算 64000");
    expect(text).toContain("压缩后估算 2934 tokens");
    expect(text).not.toContain("剩余");
  });

  it("falls back to the estimate alone for old events without budget", () => {
    const text = compressMarkerText({
      step_index: 1,
      dropped: 3,
      context_tokens: 2934,
      strategy: "truncate",
    });
    expect(text).toContain("压缩后估算 2934 tokens");
    expect(text).not.toContain("预算");
    expect(text).not.toContain("剩余");
  });
});

describe("#378 model-derived compress marker", () => {
  it("shows the budget source for every new enum value", () => {
    for (const [source, label] of [
      ["file", "文件"],
      ["env", "环境变量"],
      ["model", "模型窗口"],
      ["default", "默认"],
    ] as const) {
      const text = compressMarkerText({
        step_index: 1,
        dropped: 3,
        context_tokens: 2934,
        strategy: "truncate",
        budget: 160000,
        budget_source: source,
      });
      expect(text).toContain(`预算 160000（${label}）`);
    }
  });

  it("warns when a file override exceeds the window-safe budget", () => {
    const text = compressMarkerText({
      step_index: 1,
      dropped: 3,
      context_tokens: 2934,
      strategy: "truncate",
      budget: 500000,
      budget_source: "file",
      context_window: 200000,
    });
    expect(text).toContain("可能超过安全预算");
  });

  it("does not warn for a model-derived budget or an unscoped override", () => {
    expect(
      compressMarkerText({
        step_index: 1,
        dropped: 3,
        context_tokens: 2934,
        strategy: "truncate",
        budget: 160000,
        budget_source: "model",
        context_window: 200000,
      })
    ).not.toContain("可能超过安全预算");
    expect(
      compressMarkerText({
        step_index: 1,
        dropped: 3,
        context_tokens: 2934,
        strategy: "truncate",
        budget: 500000,
        budget_source: "file",
      })
    ).not.toContain("可能超过安全预算");
  });
});
