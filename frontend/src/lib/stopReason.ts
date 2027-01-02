import type { ChatTurn, StopReason, Task } from "../types";
import type { Round } from "./rounds";

export const STEP_BUDGET_STOP_REASON = "step_budget" as const;

const STOP_REASONS: readonly StopReason[] = [
  "round_end",
  "user_stop",
  "step_budget",
];

export function asStopReason(value: unknown): StopReason {
  return typeof value === "string" &&
    (STOP_REASONS as readonly string[]).includes(value)
    ? (value as StopReason)
    : "";
}

export function turnStopReason(
  turn: Pick<ChatTurn, "stop_reason"> | undefined
): StopReason {
  return asStopReason(turn?.stop_reason);
}

export function roundTurnStopReason(
  round: Pick<Round, "user" | "answers">
): StopReason {
  const anchor = turnStopReason(round.user);
  if (anchor) return anchor;
  for (let index = round.answers.length - 1; index >= 0; index -= 1) {
    const reason = turnStopReason(round.answers[index]);
    if (reason) return reason;
  }
  return "";
}

/** History uses its turns; the latest round prefers decisive task-level state. */
export function resolveRoundStopReason(
  round: Pick<Round, "user" | "answers">,
  latest: boolean,
  task: Pick<Task, "status" | "stop_reason">
): StopReason {
  const fromTurns = roundTurnStopReason(round);
  if (!latest) return fromTurns;
  if (task.status === "FAILED") return "";
  if (task.status === "INTERRUPTED") {
    return asStopReason(task.stop_reason) || fromTurns;
  }
  return fromTurns;
}

export function roundSystemClosing(
  round: Pick<Round, "answers">,
  task: Pick<Task, "final_answer" | "stop_reason">,
  latest: boolean
): string {
  if (latest && task.stop_reason === STEP_BUDGET_STOP_REASON) {
    return task.final_answer.trim();
  }
  const last = round.answers[round.answers.length - 1];
  return last?.role === "assistant" ? last.content.trim() : "";
}

export function roundIncompleteMessage(
  round: Pick<Round, "answers">,
  task: Pick<Task, "final_answer" | "stop_reason">,
  latest: boolean
): string {
  return (
    roundSystemClosing(round, task, latest) ||
    "本轮步数上限已用尽，未完成。"
  );
}

export function isStepBudgetParked(
  task: Pick<Task, "status" | "stop_reason">
): boolean {
  return (
    task.status === "INTERRUPTED" &&
    task.stop_reason === STEP_BUDGET_STOP_REASON
  );
}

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
