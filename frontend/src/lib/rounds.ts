import type { ChatTurn, StepRecord } from "../types";

export interface Round {
  index: number;
  user: ChatTurn;
  answers: ChatTurn[];
}

/** The backend opens every conversation with a user turn. */
export function splitRounds(conversation: ChatTurn[]): Round[] {
  const rounds: Round[] = [];
  for (const turn of conversation) {
    if (turn.role === "user") {
      rounds.push({ index: rounds.length + 1, user: turn, answers: [] });
    } else {
      rounds[rounds.length - 1]?.answers.push(turn);
    }
  }
  return rounds;
}

export function stepsForRound(steps: StepRecord[], round: number): StepRecord[] {
  return steps.filter((step) => step.round === round);
}

export type TurnVerdict = "failed" | "running" | "done";

export function turnVerdict(
  steps: readonly StepRecord[],
  live: boolean
): TurnVerdict {
  const last = steps[steps.length - 1];
  if (last?.status === "failed") return "failed";
  if (live || last?.status === "running") return "running";
  return "done";
}

const PLAN_NOTE_RE = /^计划已更新到第 \d+ 版。$/;

export function isPlanNotice(content: string): boolean {
  return PLAN_NOTE_RE.test(content.trim());
}
