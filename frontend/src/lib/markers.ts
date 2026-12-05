import {
  compressFaceParts,
  type ContextCompressedData,
  type StepRecord,
  type TraceMarker,
} from "../types";
import {
  budgetSourceLabel,
  exceedsWindowSafeBudget,
} from "./runtimeSettings";

export interface MarkerGroups {
  /** Live markers owned by a step, keyed by that step's index. */
  byStep: Map<number, TraceMarker[]>;
  /** Markers no current step owns; they render once outside the round blocks. */
  loose: TraceMarker[];
}

/**
 * Resolve each live marker to the step it belongs to (#265). Ownership is a
 * property of the task snapshot, not of a round block, so it is computed once
 * in Conversation; a marker whose step is missing stays loose instead of being
 * guessed into the newest round.
 */
export function groupMarkers(
  markers: TraceMarker[],
  steps: StepRecord[]
): MarkerGroups {
  const indexes = new Set(steps.map((step) => step.index));
  const byStep = new Map<number, TraceMarker[]>();
  const loose: TraceMarker[] = [];
  for (const marker of markers) {
    const index = marker.data.step_index;
    if (indexes.has(index)) {
      byStep.set(index, [...(byStep.get(index) ?? []), marker]);
    } else {
      loose.push(marker);
    }
  }
  return { byStep, loose };
}

/**
 * #362b compress marker face: the round budget (when the event carries it)
 * plus the post-compression estimate. Never "剩余" — the estimate is not the
 * remaining window size. Older events without `budget` keep the estimate only.
 */
export function compressMarkerText(d: ContextCompressedData): string {
  const parts = [`上下文已压缩：${compressFaceParts(d)}`];
  if (d.budget != null) {
    const source = d.budget_source
      ? `（${budgetSourceLabel(d.budget_source)}）`
      : "";
    parts.push(`预算 ${d.budget}${source}`);
  }
  if (d.context_tokens != null) {
    parts.push(`压缩后估算 ${d.context_tokens} tokens`);
  }
  if (
    d.budget != null &&
    d.budget_source != null &&
    exceedsWindowSafeBudget(d.budget, d.budget_source, d.context_window)
  ) {
    parts.push("可能超过安全预算");
  }
  return parts.join(" · ");
}
