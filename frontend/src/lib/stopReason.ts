import type { ChatTurn, Task } from "../types";

/** The one structured value shared by the helper, producer and consumer. */
export const STEP_BUDGET_STOP_REASON = "step_budget" as const;

/** #364a: only the current/latest parked round gets the structured incomplete face. */
export function isStepBudgetParked(
  task: Pick<Task, "status" | "stop_reason">
): boolean {
  return (
    task.status === "INTERRUPTED" &&
    task.stop_reason === STEP_BUDGET_STOP_REASON
  );
}

/** The persisted system closing is the notice body; no parsing / no fallback inference. */
export function stepBudgetMessage(task: Pick<Task, "final_answer">): string {
  return task.final_answer.trim() || "本轮步数上限已用尽，未完成。";
}

/**
 * Legacy parks have no cause and no answer. Show the neutral "已停下" instead
 * of "已完成"; a failed last step keeps its existing "处理失败" face.
 */
export function isLegacyParked(
  task: Pick<Task, "status" | "stop_reason" | "final_answer">,
  lastStepStatus?: string
): boolean {
  return (
    task.status === "INTERRUPTED" &&
    !task.stop_reason &&
    !task.final_answer.trim() &&
    lastStepStatus !== "failed"
  );
}

/**
 * The synthetic assistant closing is already shown by the incomplete notice.
 * Hide only that exact last turn from the answer sheet; never infer from text
 * that a different turn is a system message.
 */
export function answersWithoutSystemClosing(
  answers: readonly ChatTurn[],
  finalAnswer: string
): ChatTurn[] {
  const closing = finalAnswer.trim();
  const last = answers[answers.length - 1];
  if (
    !closing ||
    !last ||
    last.role !== "assistant" ||
    last.content.trim() !== closing
  ) {
    return answers as ChatTurn[];
  }
  return answers.slice(0, -1);
}
