import type { Task } from "../types";
import { BACKEND_UNREACHABLE } from "./copy";

export interface ResumeStepBudgetDeps {
  /** One POST /resume; the caller maps the HTTP envelope into ok/detail. */
  resume: () => Promise<{ ok: boolean; detail: string }>;
  /** Read after a successful resume; the SSE task_resumed remains authoritative. */
  getTask: () => Promise<{ task: Task | null }>;
}

export type ResumeStepBudgetOutcome =
  | { kind: "ok"; task: Task | null }
  | { kind: "error"; message: string };

const FALLBACK = "继续失败；请确认任务仍在停下且存在检查点。";

/**
 * #364a: a resume failure (notably 409) is a readable, terminal outcome for
 * this click — never a retry loop. The caller only upserts on success, so a
 * failed call cannot clear stop_reason / flip the parked task.
 */
export async function resumeStepBudget(
  deps: ResumeStepBudgetDeps
): Promise<ResumeStepBudgetOutcome> {
  try {
    const result = await deps.resume();
    if (!result.ok) {
      return { kind: "error", message: result.detail || FALLBACK };
    }
    const snapshot = await deps.getTask();
    return { kind: "ok", task: snapshot.task };
  } catch {
    return { kind: "error", message: BACKEND_UNREACHABLE };
  }
}
