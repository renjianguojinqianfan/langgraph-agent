import { describe, expect, it } from "vitest";
import type { StepRecord, ToolCallRecord } from "../types";
import {
  mountedControls,
  roundHeadline,
  roundProcess,
  roundReasoning,
  roundTools,
  thinkingFoldKey,
} from "./roundProcess";
import conversationSource from "../components/center/Conversation.tsx?raw";
import turnProcessSource from "../components/center/TurnProcess.tsx?raw";

const step = (overrides: Partial<StepRecord> = {}): StepRecord => ({
  index: 1,
  round: 1,
  thought: "",
  tool_calls: [],
  status: "done",
  ...overrides,
});

const call = (
  id: string,
  overrides: Partial<ToolCallRecord> = {}
): ToolCallRecord => ({
  id,
  tool_name: "shell",
  input: { command: "ls" },
  output: null,
  status: "success",
  ...overrides,
});

describe("roundHeadline (#363 AC1)", () => {
  it("never echoes the backend step placeholder", () => {
    const headline = roundHeadline([step({ thought: "Step 7: acting." })], "done");
    expect(headline).not.toContain("Step 7");
    expect(headline).not.toContain("acting");
    expect(headline).toBe("已完成分析");
  });

  it("uses the first non-empty reasoning line as the collapsed summary", () => {
    const headline = roundHeadline(
      [
        step({ reasoning: "\n  先确认目录结构\n再读文件  " }),
        step({ index: 2, reasoning: "第二步" }),
      ],
      "running"
    );
    expect(headline).toBe("先确认目录结构");
  });

  it("falls back to the round state when no step has reasoning", () => {
    expect(roundHeadline([step()], "running")).toBe("正在分析");
    expect(roundHeadline([step()], "failed")).toBe("本轮处理失败");
    expect(roundHeadline([step()], "incomplete")).toBe("本轮未完成");
    expect(roundHeadline([step()], "stopped")).toBe("本轮已停下");
  });

  it("keeps step.thought out of the whole process model", () => {
    const proc = roundProcess({
      steps: [step({ thought: "Step 7: acting." })],
    });
    expect(JSON.stringify(proc)).not.toContain("Step 7");
    expect(JSON.stringify(proc)).not.toContain("acting");
  });
});

describe("roundReasoning (#363 AC2: character count)", () => {
  it("sums trimmed reasoning lengths and joins the non-empty parts", () => {
    const result = roundReasoning([
      step({ reasoning: "  alpha  " }),
      step({ index: 2, reasoning: "beta\ngamma" }),
      step({ index: 3, reasoning: " \n " }),
      step({ index: 4 }),
    ]);
    expect(result.chars).toBe(5 + 10);
    expect(result.text).toBe("alpha\n\nbeta\ngamma");
  });

  it("reports 0 / empty text for a non-thinking model or old records", () => {
    const result = roundReasoning([step(), step({ index: 2, reasoning: "" })]);
    expect(result.chars).toBe(0);
    expect(result.text).toBe("");
  });

  it("renders no thinking body when every reasoning value is blank", () => {
    const proc = roundProcess({ steps: [step({ reasoning: "   " })] });
    expect(proc.reasoningChars).toBe(0);
    expect(proc.hasBody).toBe(false);
  });
});

describe("roundTools (#363 AC3: all tools, original order)", () => {
  it("flattens every step's tool calls in step order", () => {
    const first = call("a", { tool_name: "read_file" });
    const second = call("b", { status: "failed", error: "boom" });
    const third = call("c", { tool_name: "write_file" });
    const proc = roundProcess({
      steps: [
        step({ tool_calls: [first, second] }),
        step({ index: 2, tool_calls: [third] }),
      ],
    });

    expect(proc.tools.map((tool) => tool.id)).toEqual(["a", "b", "c"]);
    expect(proc.toolCount).toBe(3);
    expect(proc.tools[1]).toEqual(second);
    expect(proc.tools[1].status).toBe("failed");
    expect(proc.tools[1].error).toBe("boom");
  });

  it("roundTools is the same flatMap contract the count uses", () => {
    const steps = [
      step({ tool_calls: [call("a")] }),
      step({ index: 2, tool_calls: [call("b"), call("c")] }),
    ];
    expect(roundTools(steps).map((tool) => tool.id)).toEqual(
      steps.flatMap((item) => item.tool_calls.map((tool) => tool.id))
    );
  });
});

describe("round state (#363 AC4: park matrix)", () => {
  it("live is running even before an answer exists", () => {
    const proc = roundProcess({ steps: [step()], live: true, hasAnswer: false });
    expect(proc.state).toBe("running");
    expect(proc.label).toBe("执行中");
  });

  it("the current/latest step_budget round is incomplete", () => {
    const proc = roundProcess({
      steps: [step()],
      stopReason: "step_budget",
      hasAnswer: false,
    });
    expect(proc.state).toBe("incomplete");
    expect(proc.label).toBe("未完成");
  });

  it("user_stop is stopped, never incomplete", () => {
    const proc = roundProcess({
      steps: [step()],
      stopReason: "user_stop",
      hasAnswer: false,
    });
    expect(proc.state).toBe("stopped");
    expect(proc.label).toBe("已停下");
    expect(proc.label).not.toBe("未完成");
  });

  it("user_stop stays neutral even when the round already has an answer", () => {
    expect(
      roundProcess({
        steps: [step()],
        stopReason: "user_stop",
        hasAnswer: true,
      }).state
    ).toBe("stopped");
  });

  it("a historical round without an answer is stopped", () => {
    expect(roundProcess({ steps: [step()], hasAnswer: false }).state).toBe(
      "stopped"
    );
  });

  it("a historical round with an answer is done", () => {
    const proc = roundProcess({ steps: [step()], hasAnswer: true });
    expect(proc.state).toBe("done");
    expect(proc.label).toBe("已完成");
  });

  it("round_end keeps the normal completed face", () => {
    expect(
      roundProcess({
        steps: [step()],
        stopReason: "round_end",
        hasAnswer: true,
      }).state
    ).toBe("done");
  });

  it("legacy parked rounds keep the neutral stopped face", () => {
    expect(
      roundProcess({
        steps: [step()],
        legacyParked: true,
        hasAnswer: true,
      }).state
    ).toBe("stopped");
  });

  it("a failed last step wins over the neutral stopped face", () => {
    const proc = roundProcess({
      steps: [step({ status: "failed" })],
      hasAnswer: false,
    });
    expect(proc.state).toBe("failed");
    expect(proc.label).toBe("处理失败");
  });

  it("step_budget wins over a failed last step (#364a priority)", () => {
    expect(
      roundProcess({
        steps: [step({ status: "failed" })],
        stopReason: "step_budget",
        hasAnswer: false,
      }).state
    ).toBe("incomplete");
  });
});

describe("roundProcess (#363 AC5: distinct final faces)", () => {
  it("keeps answer, incomplete and stopped labels distinct", () => {
    const done = roundProcess({ steps: [step()], hasAnswer: true });
    const incomplete = roundProcess({
      steps: [step()],
      stopReason: "step_budget",
      hasAnswer: false,
    });
    const stopped = roundProcess({ steps: [step()], hasAnswer: false });
    expect(new Set([done.label, incomplete.label, stopped.label]).size).toBe(3);
  });
});

describe("disclosure wiring (#379 review)", () => {
  it("omits aria-controls while the body is unmounted", () => {
    expect(mountedControls(false, ":body:")).toBeUndefined();
  });

  it("names the body id only while it is mounted", () => {
    expect(mountedControls(true, ":body:")).toBe(":body:");
  });

  it("keeps the thinking fold key stable across reasoning updates", () => {
    const before = thinkingFoldKey("task-a", 1);
    const afterReasoningUpdate = thinkingFoldKey("task-a", 1);
    expect(afterReasoningUpdate).toBe(before);
  });

  it("resets the thinking fold key on a task or round identity change", () => {
    expect(thinkingFoldKey("task-a", 1)).not.toBe(thinkingFoldKey("task-b", 1));
    expect(thinkingFoldKey("task-a", 1)).not.toBe(thinkingFoldKey("task-a", 2));
  });
});

describe("main transcript source guard (#363 AC1)", () => {
  const FORBIDDEN = [
    { name: "step.thought", pattern: /\bstep\.thought\b/ },
    { name: "StepRow", pattern: /\bStepRow\b/ },
    { name: "stepSummary", pattern: /\bstepSummary\b/ },
  ];

  function transcriptOffenders(source: string): string[] {
    return FORBIDDEN.filter(({ pattern }) => pattern.test(source)).map(
      ({ name }) => name
    );
  }

  it("rejects the exact contracts and ignores unrelated thought words", () => {
    expect(transcriptOffenders("const title = step.thought;")).toEqual([
      "step.thought",
    ]);
    expect(transcriptOffenders("const thoughtCount = 3;")).toEqual([]);
    expect(transcriptOffenders("<StepRow />")).toEqual(["StepRow"]);
  });

  it("main transcript sources do not read step.thought or mount the step row", () => {
    for (const source of [conversationSource, turnProcessSource]) {
      expect(transcriptOffenders(source)).toEqual([]);
    }
  });
});
