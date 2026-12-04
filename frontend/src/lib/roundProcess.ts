import type { StepRecord, StopReason, ToolCallRecord } from "../types";
import { stepHasReasoning } from "./reasoning";
import { turnVerdict } from "./rounds";
import { STEP_BUDGET_STOP_REASON } from "./stopReason";

/** The one round-level face the transcript renders (#363). */
export type RoundProcessState =
  | "running"
  | "failed"
  | "incomplete"
  | "stopped"
  | "done";

export interface RoundProcessInput {
  steps: readonly StepRecord[];
  live?: boolean;
  /** Latest-only park cause from `Task.stop_reason`; never inferred from text. */
  stopReason?: StopReason;
  /** Whether the round delivered at least one assistant turn. */
  hasAnswer?: boolean;
  /** Legacy latest round with no cause and no answer (#364a). */
  legacyParked?: boolean;
}

export interface RoundReasoning {
  /** Non-empty step reasoning joined for the one round-level fold. */
  text: string;
  /** Sum of `reasoning.trim().length`; blank values contribute nothing. */
  chars: number;
}

export interface RoundProcess {
  state: RoundProcessState;
  label: string;
  /** Collapsed-round summary: first reasoning line, never `step.thought`. */
  headline: string;
  reasoning: string;
  reasoningChars: number;
  /** Every tool call in the round, in `steps.flatMap` order (#363 AC3). */
  tools: ToolCallRecord[];
  toolCount: number;
  stepCount: number;
  /** Whether expanding the round would reveal reasoning or tools (markers
   * are added by the component, which knows their ownership). */
  hasBody: boolean;
}

const LABEL: Record<RoundProcessState, string> = {
  running: "执行中",
  failed: "处理失败",
  incomplete: "未完成",
  stopped: "已停下",
  done: "已完成",
};

const HEADLINE: Record<RoundProcessState, string> = {
  running: "正在分析",
  failed: "本轮处理失败",
  incomplete: "本轮未完成",
  stopped: "本轮已停下",
  done: "已完成分析",
};

export function roundReasoning(
  steps: readonly StepRecord[]
): RoundReasoning {
  const parts = steps
    .filter((step) => stepHasReasoning(step))
    .map((step) => step.reasoning!.trim());
  return {
    text: parts.join("\n\n"),
    chars: parts.reduce((sum, part) => sum + part.length, 0),
  };
}

export function roundTools(steps: readonly StepRecord[]): ToolCallRecord[] {
  return steps.flatMap((step) => step.tool_calls);
}

export function roundState({
  steps,
  live = false,
  stopReason,
  hasAnswer = true,
  legacyParked = false,
}: RoundProcessInput): RoundProcessState {
  const verdict = turnVerdict(steps, live);
  if (!live && stopReason === STEP_BUDGET_STOP_REASON) return "incomplete";
  if (verdict === "failed") return "failed";
  if (live || verdict === "running") return "running";
  if (stopReason === "user_stop" || legacyParked || !hasAnswer) return "stopped";
  return "done";
}

/**
 * Collapsed-round copy. The backend's `StepRecord.thought` still carries
 * `Step N: acting.` placeholders for the trace/event face; this function never
 * reads that field, so the main transcript cannot render them (#363 AC1).
 */
export function roundHeadline(
  steps: readonly StepRecord[],
  state: RoundProcessState
): string {
  for (const step of steps) {
    if (!stepHasReasoning(step)) continue;
    const firstLine = step.reasoning!.trim().split(/\r?\n/, 1)[0]?.trim();
    if (firstLine) return firstLine;
  }
  return HEADLINE[state];
}

export function roundProcess(input: RoundProcessInput): RoundProcess {
  const state = roundState(input);
  const { text: reasoning, chars: reasoningChars } = roundReasoning(
    input.steps
  );
  const tools = roundTools(input.steps);
  return {
    state,
    label: LABEL[state],
    headline: roundHeadline(input.steps, state),
    reasoning,
    reasoningChars,
    tools,
    toolCount: tools.length,
    stepCount: input.steps.length,
    hasBody: reasoningChars > 0 || tools.length > 0,
  };
}
