import type { ChatTurn, StopReason, Task } from "../types";
import type { Round } from "./rounds";

/** The one structured value shared by the helper, producer and consumer. */
export const STEP_BUDGET_STOP_REASON = "step_budget" as const;

const STOP_REASONS: readonly StopReason[] = [
  "round_end",
  "user_stop",
  "step_budget",
];

/** Narrow an untrusted snapshot/event value to the structured stop reason set. */
export function asStopReason(value: unknown): StopReason {
  return typeof value === "string" &&
    (STOP_REASONS as readonly string[]).includes(value)
    ? (value as StopReason)
    : "";
}

/** #395: the structured cause carried by one persisted turn ("" when absent). */
export function turnStopReason(
  turn: Pick<ChatTurn, "stop_reason"> | undefined
): StopReason {
  return asStopReason(turn?.stop_reason);
}

/**
 * #395: the per-round cause read from the round's persisted turns, never from
 * text prefixes. The round's opening user turn is the anchor; a closing
 * assistant turn repeats the same value.
 */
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

/**
 * #395: the cause for one rendered round. Historical rounds read their own
 * turns. The latest round prefers the task-level state when it is decisive:
 * FAILED always has no structured cause, and an INTERRUPTED with a non-empty
 * Task.stop_reason uses that cause (so a stale per-turn label from a previous
 * attempt never masks user_stop / step_budget). Only when task.stop_reason is
 * empty does the latest INTERRUPTED round fall back to its turn fields.
 */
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

/**
 * The persisted deterministic closing for a `step_budget` round. The latest
 * parked round reads `Task.final_answer` (existing #364a contract); a
 * historical round reads its own closing assistant turn instead of the
 * current task's answer.
 */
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

/** Notice body for a `step_budget` round, with the historical closing or fallback. */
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

/** #364a: only the current/latest parked round gets the structured incomplete face. */
export function isStepBudgetParked(
  task: Pick<Task, "status" | "stop_reason">
): boolean {
  return (
    task.status === "INTERRUPTED" &&
    task.stop_reason === STEP_BUDGET_STOP_REASON
  );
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
