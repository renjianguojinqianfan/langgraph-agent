import type { StepRecord, StopReason, ToolCallRecord } from "../types";
import { turnVerdict } from "./rounds";
import { STEP_BUDGET_STOP_REASON } from "./stopReason";

export type RoundProcessState =
  | "running"
  | "failed"
  | "incomplete"
  | "stopped"
  | "done";

export interface RoundProcessInput {
  steps: readonly StepRecord[];
  live?: boolean;
  stopReason?: StopReason;
  hasAnswer?: boolean;
  legacyParked?: boolean;
}

export interface RoundReasoning {
  text: string;
  chars: number;
}

export interface RoundProcess {
  state: RoundProcessState;
  label: string;
  headline: string;
  reasoning: string;
  reasoningChars: number;
  tools: ToolCallRecord[];
  toolCount: number;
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

function trimmedReasoning(step: Pick<StepRecord, "reasoning">): string {
  return typeof step.reasoning === "string" ? step.reasoning.trim() : "";
}

export function mountedControls(
  open: boolean,
  id: string
): string | undefined {
  return open ? id : undefined;
}

export function thinkingFoldKey(
  taskId: string | undefined,
  round: number | undefined
): string {
  return `${taskId ?? ""}:${round ?? ""}`;
}

export function roundReasoning(
  steps: readonly StepRecord[]
): RoundReasoning {
  const parts = steps
    .map((step) => trimmedReasoning(step))
    .filter((text) => text.length > 0);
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

export function roundHeadline(
  steps: readonly StepRecord[],
  state: RoundProcessState
): string {
  for (const step of steps) {
    const text = trimmedReasoning(step);
    if (!text) continue;
    const firstLine = text.split(/\r?\n/, 1)[0]?.trim();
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
    hasBody: reasoningChars > 0 || tools.length > 0,
  };
}
