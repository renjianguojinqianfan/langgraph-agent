import { describe, expect, it, vi } from "vitest";
import type { Task } from "../types";
import {
  APPROVE_PLAN_MESSAGE,
  approvePlanAffordance,
  runApprovePlan,
  type ApprovePlanInput,
} from "./approvePlan";

const BASE: ApprovePlanInput = {
  status: "INTERRUPTED",
  mode: "plan",
  planText: "# Plan\n\n1. one",
  editing: false,
  loading: false,
  loadError: "",
  authExpired: false,
  retryPending: false,
  phase: "idle",
};

const input = (overrides: Partial<ApprovePlanInput> = {}): ApprovePlanInput => ({
  ...BASE,
  ...overrides,
});

function task(overrides: Partial<Task> = {}): Task {
  return {
    id: "t1",
    title: "plan approval",
    user_input: "fix it",
    workspace: "/workspace",
    model: "",
    status: "INTERRUPTED",
    mode: "plan",
    steps: [],
    plan_version: 1,
    conversation: [],
    final_answer: "",
    created_at: "2026-11-30T00:00:00Z",
    updated_at: "2026-11-30T00:00:00Z",
    ...overrides,
  };
}

describe("approvePlanAffordance (计划批准交接的显示矩阵)", () => {
  it("计划正常停下时显示且可点", () => {
    const a = approvePlanAffordance(input());
    expect(a).toMatchObject({
      visible: true,
      enabled: true,
      retry: false,
      busy: false,
      label: "按计划执行",
    });
  });

  it("编辑中显示但禁用，并给原因", () => {
    const a = approvePlanAffordance(input({ editing: true }));
    expect(a).toMatchObject({
      visible: true,
      enabled: false,
      label: "按计划执行",
      reason: "先保存或取消编辑",
    });
  });

  it("失败任务不显示，走输入框续说", () => {
    const a = approvePlanAffordance(input({ status: "FAILED" }));
    expect(a.visible).toBe(false);
    expect(a.reason).toBe("失败任务用输入框续说");
  });

  it("执行模式停下不显示，避免变成通用继续执行", () => {
    const a = approvePlanAffordance(input({ mode: "build" }));
    expect(a.visible).toBe(false);
    expect(a.reason).toBe("已在执行模式；用输入框继续");
  });

  it("无计划 / 加载中 / 读取失败 / 登录过期都不显示", () => {
    expect(approvePlanAffordance(input({ planText: "  " })).reason).toBe("尚无计划");
    expect(approvePlanAffordance(input({ loading: true })).reason).toBe("计划加载中");
    expect(approvePlanAffordance(input({ loadError: "读取失败" })).reason).toBe(
      "计划读取失败，先重试读取"
    );
    expect(approvePlanAffordance(input({ authExpired: true })).reason).toBe(
      "登录已过期，先重新登录"
    );
  });

  it("运行中 / 启动中不显示", () => {
    expect(approvePlanAffordance(input({ status: "RUNNING" })).visible).toBe(false);
    expect(approvePlanAffordance(input({ status: "PENDING" })).visible).toBe(false);
  });

  it("半成功后模式已是执行，按钮变重试发送", () => {
    const a = approvePlanAffordance(
      input({ mode: "build", retryPending: true })
    );
    expect(a).toMatchObject({
      visible: true,
      enabled: true,
      retry: true,
      label: "重试发送",
    });
  });

  it("半成功后进入编辑，重试先要求保存", () => {
    const a = approvePlanAffordance(
      input({ mode: "build", retryPending: true, editing: true })
    );
    expect(a).toMatchObject({
      visible: true,
      enabled: false,
      retry: true,
      label: "重试发送",
      reason: "先保存或取消编辑",
    });
  });

  it("两条请求在飞时显示进行中标签并禁用", () => {
    const mode = approvePlanAffordance(input({ phase: "mode" }));
    expect(mode).toMatchObject({
      visible: true,
      enabled: false,
      busy: true,
      label: "正在切到执行…",
    });
    const send = approvePlanAffordance(input({ mode: "build", phase: "send" }));
    expect(send).toMatchObject({
      visible: true,
      enabled: false,
      busy: true,
      label: "正在发送…",
    });
  });

  it("请求在飞时任务已开跑，按钮消失", () => {
    const a = approvePlanAffordance(input({ status: "RUNNING", phase: "send" }));
    expect(a.visible).toBe(false);
  });
});

describe("runApprovePlan (两次请求的顺序与半成功判断)", () => {
  it("模式切换失败时不发消息", async () => {
    const putMode = vi.fn(async () => ({ ok: false, detail: "网络不可达" }));
    const sendMessage = vi.fn(async () => ({
      ok: true,
      detail: "",
      task: task({ status: "RUNNING", mode: "build" }),
    }));
    const getTask = vi.fn(async () => ({ task: null, status: 0, detail: "" }));

    const outcome = await runApprovePlan({ putMode, sendMessage, getTask }, false);

    expect(outcome).toEqual({
      kind: "mode-error",
      message: "切换模式失败：网络不可达",
    });
    expect(sendMessage).not.toHaveBeenCalled();
    expect(getTask).not.toHaveBeenCalled();
  });

  it("两步都成功时返回消息响应里的任务", async () => {
    const running = task({ status: "RUNNING", mode: "build" });
    const putMode = vi.fn(async () => ({ ok: true, detail: "" }));
    const sendMessage = vi.fn(async () => ({
      ok: true,
      detail: "",
      task: running,
    }));
    const getTask = vi.fn(async () => ({ task: null, status: 0, detail: "" }));
    const onModeChanged = vi.fn();

    const outcome = await runApprovePlan(
      { putMode, sendMessage, getTask, onModeChanged },
      false
    );

    expect(outcome).toEqual({ kind: "ok", task: running });
    expect(onModeChanged).toHaveBeenCalledTimes(1);
    expect(getTask).not.toHaveBeenCalled();
  });

  it("消息响应丢了但刷新看到任务已开跑，按成功处理", async () => {
    const running = task({ status: "RUNNING", mode: "build" });
    const putMode = vi.fn(async () => ({ ok: true, detail: "" }));
    const sendMessage = vi.fn(async () => ({
      ok: false,
      detail: "响应丢失",
      task: null,
    }));
    const getTask = vi.fn(async () => ({
      task: running,
      status: 200,
      detail: "",
    }));

    const outcome = await runApprovePlan({ putMode, sendMessage, getTask }, false);

    expect(outcome).toEqual({ kind: "ok", task: running });
  });

  it("刷新后仍停着，返回半成功与重试提示", async () => {
    const parked = task({ status: "INTERRUPTED", mode: "build" });
    const putMode = vi.fn(async () => ({ ok: true, detail: "" }));
    const sendMessage = vi.fn(async () => ({
      ok: false,
      detail: "网络不可达",
      task: null,
    }));
    const getTask = vi.fn(async () => ({
      task: parked,
      status: 200,
      detail: "",
    }));

    const outcome = await runApprovePlan({ putMode, sendMessage, getTask }, false);

    expect(outcome).toEqual({
      kind: "send-error",
      message: "已切到执行，但启动失败：网络不可达",
      task: parked,
    });
  });

  it("重试只发消息，不再切一次模式", async () => {
    const running = task({ status: "RUNNING", mode: "build" });
    const putMode = vi.fn(async () => ({ ok: true, detail: "" }));
    const sendMessage = vi.fn(async () => ({
      ok: true,
      detail: "",
      task: running,
    }));
    const getTask = vi.fn(async () => ({ task: null, status: 0, detail: "" }));

    const outcome = await runApprovePlan({ putMode, sendMessage, getTask }, true);

    expect(outcome).toEqual({ kind: "ok", task: running });
    expect(putMode).not.toHaveBeenCalled();
    expect(sendMessage).toHaveBeenCalledTimes(1);
  });

  it("消息响应成功但没带任务时补一次刷新", async () => {
    const refreshed = task({ status: "RUNNING", mode: "build" });
    const putMode = vi.fn(async () => ({ ok: true, detail: "" }));
    const sendMessage = vi.fn(async () => ({ ok: true, detail: "", task: null }));
    const getTask = vi.fn(async () => ({
      task: refreshed,
      status: 200,
      detail: "",
    }));

    const outcome = await runApprovePlan({ putMode, sendMessage, getTask }, false);

    expect(outcome).toEqual({ kind: "ok", task: refreshed });
    expect(getTask).toHaveBeenCalledTimes(1);
  });

  it("固定消息是真实的用户回合文本", () => {
    expect(APPROVE_PLAN_MESSAGE).toBe("按计划开始执行");
  });
});
