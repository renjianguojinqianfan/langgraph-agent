import type { Task, TaskMode, TaskStatus } from "../types";
import { isStoppable } from "./taskState";

/** The user turn the approval shortcut sends. It is a real conversation turn,
 * not a request-only anchor: the model sees an explicit "start executing". */
export const APPROVE_PLAN_MESSAGE = "按计划开始执行";

export type ApprovePhase = "idle" | "mode" | "send";

/**
 * Everything the button's face depends on. Kept plain so the matrix can be
 * asserted in the node-only vitest environment (D-24): no React, no fetch.
 */
export interface ApprovePlanInput {
  status: TaskStatus;
  mode: TaskMode;
  planText: string;
  editing: boolean;
  loading: boolean;
  loadError: string;
  authExpired: boolean;
  /** A previous attempt switched to build but failed to send the message. */
  retryPending: boolean;
  /** The in-flight half of the two-request flow. */
  phase: ApprovePhase;
}

export interface ApprovePlanAffordance {
  visible: boolean;
  enabled: boolean;
  retry: boolean;
  busy: boolean;
  label: string;
  reason: string;
}

function hidden(reason: string): ApprovePlanAffordance {
  return {
    visible: false,
    enabled: false,
    retry: false,
    busy: false,
    label: "",
    reason,
  };
}

function shown(
  overrides: Partial<ApprovePlanAffordance> & Pick<ApprovePlanAffordance, "label">
): ApprovePlanAffordance {
  return {
    visible: true,
    enabled: false,
    retry: false,
    busy: false,
    reason: "",
    ...overrides,
  };
}

/**
 * The strict visibility matrix from the design interview:
 * only a normally parked plan-mode round gets the action. FAILED, a build-mode
 * park, a running task, an empty plan, a failed read and an expired login all
 * hide it; an unsaved editor draft disables it.
 */
export function approvePlanAffordance(input: ApprovePlanInput): ApprovePlanAffordance {
  const ready =
    input.status === "INTERRUPTED" &&
    input.planText.trim() !== "" &&
    !input.loading &&
    !input.loadError &&
    !input.authExpired;

  if (input.phase !== "idle") {
    if (!ready) return hidden("正在处理上一个动作…");
    return shown({
      enabled: false,
      retry: input.retryPending,
      busy: true,
      label: input.phase === "mode" ? "正在切到执行…" : "正在发送…",
      reason:
        input.phase === "mode"
          ? "正在切到执行模式…"
          : "正在发送「按计划开始执行」…",
    });
  }

  if (input.status === "RUNNING" || input.status === "PENDING") {
    return hidden("任务运行中，计划只读");
  }
  if (input.status === "FAILED") return hidden("失败任务用输入框续说");
  if (input.loading) return hidden("计划加载中");
  if (input.loadError) return hidden("计划读取失败，先重试读取");
  if (input.authExpired) return hidden("登录已过期，先重新登录");
  if (input.planText.trim() === "") return hidden("尚无计划");

  if (input.retryPending) {
    return shown({
      enabled: !input.editing,
      retry: true,
      label: "重试发送",
      reason: input.editing ? "先保存或取消编辑" : "上次已切到执行，消息未发出",
    });
  }

  if (input.mode !== "plan") {
    return hidden("已在执行模式；用输入框继续");
  }
  if (input.editing) {
    return shown({
      enabled: false,
      label: "按计划执行",
      reason: "先保存或取消编辑",
    });
  }
  return shown({ enabled: true, label: "按计划执行" });
}

export interface ApprovePlanDeps {
  putMode: () => Promise<{ ok: boolean; detail: string }>;
  sendMessage: () => Promise<{ ok: boolean; detail: string; task: Task | null }>;
  getTask: () => Promise<{ task: Task | null; status: number; detail: string }>;
  /** Called after the mode switch succeeds, before the message is sent. */
  onModeChanged?: () => void;
}

export type ApprovePlanOutcome =
  | { kind: "ok"; task: Task | null }
  | { kind: "mode-error"; message: string }
  | { kind: "send-error"; message: string; task: Task | null };

/**
 * The two-request approval flow. The message send is not idempotent, so a
 * failed send is never retried automatically. Instead the task is refetched:
 * a RUNNING/PENDING snapshot means the response was lost after the server
 * accepted it, which is a success; an INTERRUPTED build-mode snapshot is the
 * recoverable half-success the UI offers "重试发送" for.
 */
export async function runApprovePlan(
  deps: ApprovePlanDeps,
  retry: boolean
): Promise<ApprovePlanOutcome> {
  if (!retry) {
    const mode = await deps.putMode();
    if (!mode.ok) {
      return { kind: "mode-error", message: `切换模式失败：${mode.detail}` };
    }
    deps.onModeChanged?.();
  }

  const sent = await deps.sendMessage();
  if (sent.ok) {
    const task = sent.task ?? (await deps.getTask()).task;
    return { kind: "ok", task };
  }

  const refreshed = await deps.getTask();
  if (refreshed.task && isStoppable(refreshed.task.status)) {
    return { kind: "ok", task: refreshed.task };
  }
  return {
    kind: "send-error",
    message: `已切到执行，但启动失败：${sent.detail}`,
    task: refreshed.task ?? sent.task,
  };
}
