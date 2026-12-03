import { describe, expect, it } from "vitest";
import type { Task } from "../types";
import { resumeStepBudget } from "./resumeStepBudget";

function parked(): Task {
  return {
    id: "t1",
    title: "任务",
    user_input: "做点事",
    workspace: "E:/work",
    model: "",
    status: "INTERRUPTED",
    mode: "build",
    steps: [],
    plan_version: 0,
    conversation: [{ role: "user", content: "做点事" }],
    final_answer: "未完成：本轮已达到 2 步上限。",
    stop_reason: "step_budget",
    error: null,
    created_at: "",
    updated_at: "",
    subtasks: [],
  };
}

describe("#364 resume 失败面", () => {
  it("409 返回可读原因，只调用一次，不刷新也不动停因/状态", async () => {
    let resumeCalls = 0;
    let getTaskCalls = 0;
    const task = parked();

    const outcome = await resumeStepBudget({
      resume: async () => {
        resumeCalls += 1;
        return { ok: false, detail: "没有可用的检查点；请先发一条消息。" };
      },
      getTask: async () => {
        getTaskCalls += 1;
        return { task };
      },
    });

    expect(outcome).toEqual({
      kind: "error",
      message: "没有可用的检查点；请先发一条消息。",
    });
    expect(resumeCalls).toBe(1);
    expect(getTaskCalls).toBe(0);
    expect(task.status).toBe("INTERRUPTED");
    expect(task.stop_reason).toBe("step_budget");
  });

  it("网络失败也给可读原因，不自动重试", async () => {
    let resumeCalls = 0;
    const outcome = await resumeStepBudget({
      resume: async () => {
        resumeCalls += 1;
        throw new Error("offline");
      },
      getTask: async () => ({ task: parked() }),
    });

    expect(outcome.kind).toBe("error");
    expect(outcome.kind === "error" ? outcome.message : "").toContain("无法连接");
    expect(resumeCalls).toBe(1);
  });

  it("成功后只刷新一次并把快照交给调用方", async () => {
    let getTaskCalls = 0;
    const task = { ...parked(), status: "RUNNING" as const, stop_reason: "" as const };

    const outcome = await resumeStepBudget({
      resume: async () => ({ ok: true, detail: "" }),
      getTask: async () => {
        getTaskCalls += 1;
        return { task };
      },
    });

    expect(outcome).toEqual({ kind: "ok", task });
    expect(getTaskCalls).toBe(1);
  });
});
