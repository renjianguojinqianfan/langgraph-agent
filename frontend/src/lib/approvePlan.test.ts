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
    expect(approvePlanAffordance(input())).toMatchObject({
      visible: true,
      enabled: true,
      busy: false,
      label: "按计划执行",
    });
  });

  it("编辑中显示但禁用，并给原因", () => {
    expect(approvePlanAffordance(input({ editing: true }))).toMatchObject({
      visible: true,
      enabled: false,
      label: "按计划执行",
      reason: "先保存或取消编辑",
    });
  });

  it("编辑中清空草稿仍显示禁用，不伪装成无计划", () => {
    expect(
      approvePlanAffordance(input({ editing: true, planText: "" }))
    ).toMatchObject({
      visible: true,
      enabled: false,
      label: "按计划执行",
      reason: "先保存或取消编辑",
    });
  });

  it("失败任务不显示，走输入框续说", () => {
    expect(approvePlanAffordance(input({ status: "FAILED" })).visible).toBe(false);
  });

  it("执行模式停下不显示，避免变成通用继续执行", () => {
    expect(approvePlanAffordance(input({ mode: "build" })).visible).toBe(false);
  });

  it("无计划 / 加载中 / 读取失败 / 登录过期都不显示", () => {
    expect(approvePlanAffordance(input({ planText: "  " })).visible).toBe(false);
    expect(approvePlanAffordance(input({ loading: true })).visible).toBe(false);
    expect(approvePlanAffordance(input({ loadError: "读取失败" })).visible).toBe(false);
    expect(approvePlanAffordance(input({ authExpired: true })).visible).toBe(false);
  });

  it("运行中 / 启动中不显示", () => {
    expect(approvePlanAffordance(input({ status: "RUNNING" })).visible).toBe(false);
    expect(approvePlanAffordance(input({ status: "PENDING" })).visible).toBe(false);
  });

  it("半成功后模式已是执行，按钮变重试发送", () => {
    expect(
      approvePlanAffordance(input({ mode: "build", retryPending: true }))
    ).toMatchObject({
      visible: true,
      enabled: true,
      label: "重试发送",
    });
  });

  it("半成功后进入编辑，重试先要求保存", () => {
    expect(
      approvePlanAffordance(
        input({ mode: "build", retryPending: true, editing: true })
      )
    ).toMatchObject({
      visible: true,
      enabled: false,
      label: "重试发送",
      reason: "先保存或取消编辑",
    });
  });

  it("半成功但计划被清空时不显示", () => {
    expect(
      approvePlanAffordance(
        input({ mode: "build", retryPending: true, planText: "" })
      ).visible
    ).toBe(false);
  });

  it("两条请求在飞时显示进行中标签并禁用", () => {
    expect(approvePlanAffordance(input({ phase: "mode" }))).toMatchObject({
      visible: true,
      enabled: false,
      busy: true,
      label: "正在切到执行…",
    });
    expect(
      approvePlanAffordance(input({ mode: "build", phase: "send" }))
    ).toMatchObject({
      visible: true,
      enabled: false,
      busy: true,
      label: "正在发送…",
    });
  });

  it("请求在飞时任务已开跑，按钮消失", () => {
    expect(
      approvePlanAffordance(input({ status: "RUNNING", phase: "send" })).visible
    ).toBe(false);
  });
});

describe("runApprovePlan (两次请求的顺序与半成功判断)", () => {
  it("模式切换失败时不发消息，先探一次任务读", async () => {
    const putMode = vi.fn(async () => ({ ok: false, detail: "网络不可达" }));
    const sendMessage = vi.fn(async () => ({
      ok: true,
      detail: "",
      task: task({ status: "RUNNING", mode: "build" }),
    }));
    const getTask = vi.fn(async () => ({ task: null }));

    const outcome = await runApprovePlan({ putMode, sendMessage, getTask }, false);

    expect(outcome).toEqual({
      kind: "mode-error",
      message: "切换模式失败：网络不可达",
    });
    expect(sendMessage).not.toHaveBeenCalled();
    expect(getTask).toHaveBeenCalledTimes(1);
  });

  it("两步都成功时返回消息响应里的任务", async () => {
    const running = task({ status: "RUNNING", mode: "build" });
    const putMode = vi.fn(async () => ({ ok: true, detail: "" }));
    const sendMessage = vi.fn(async () => ({
      ok: true,
      detail: "",
      task: running,
    }));
    const getTask = vi.fn(async () => ({ task: null }));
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
    const getTask = vi.fn(async () => ({ task: running }));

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
    const getTask = vi.fn(async () => ({ task: parked }));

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
    const getTask = vi.fn(async () => ({ task: null }));

    const outcome = await runApprovePlan({ putMode, sendMessage, getTask }, true);

    expect(outcome).toEqual({ kind: "ok", task: running });
    expect(putMode).not.toHaveBeenCalled();
    expect(sendMessage).toHaveBeenCalledTimes(1);
  });

  it("消息响应成功但没带任务时补一次刷新", async () => {
    const refreshed = task({ status: "RUNNING", mode: "build" });
    const putMode = vi.fn(async () => ({ ok: true, detail: "" }));
    const sendMessage = vi.fn(async () => ({ ok: true, detail: "", task: null }));
    const getTask = vi.fn(async () => ({ task: refreshed }));

    const outcome = await runApprovePlan({ putMode, sendMessage, getTask }, false);

    expect(outcome).toEqual({ kind: "ok", task: refreshed });
    expect(getTask).toHaveBeenCalledTimes(1);
  });

  it("固定消息是真实的用户回合文本", () => {
    expect(APPROVE_PLAN_MESSAGE).toBe("按计划开始执行");
  });
});
