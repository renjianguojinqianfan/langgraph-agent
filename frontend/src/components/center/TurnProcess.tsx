import { useEffect, useId, useState } from "react";
import { cx } from "../../lib/cx";
import { LONG_TEXT } from "../../lib/longContent";
import {
  mountedControls,
  roundProcess,
  thinkingFoldKey,
  type RoundProcessState,
} from "../../lib/roundProcess";
import type { StepRecord, StopReason, TraceMarker } from "../../types";
import { Icon } from "../ui/Icon";
import { CompressMarker } from "./CompressMarker";
import { DisclosureHead } from "./DisclosureHead";
import { ToolRow } from "./ToolRow";

interface TurnProcessProps {
  steps: StepRecord[];
  /** Markers owned by these steps; ownership is resolved in Conversation. */
  markers: TraceMarker[];
  /** The round currently running: opens by itself and keeps live status. */
  live?: boolean;
  /** Owning task identity, so the thinking fold resets on a task switch. */
  taskId?: string;
  /** Whether this round delivered at least one assistant turn. */
  hasAnswer?: boolean;
  /** #364a: only the current/latest parked round carries a stop cause. */
  stopReason?: StopReason;
  /** Legacy park with no cause and no answer: neutral "已停下", not "已完成". */
  legacyParked?: boolean;
}

const DOT: Record<RoundProcessState, string> = {
  running: "bg-signal-now animate-pulse",
  failed: "bg-state-danger",
  incomplete: "bg-state-warn",
  stopped: "bg-state-warn",
  done: "bg-tertiary",
};

/**
 * One answer's execution disclosure (#265), round-level since #363: the
 * collapsed row summarises the round, and expanding reveals one thinking fold
 * plus every tool call in the round. The turn number itself is never rendered.
 */
export function TurnProcess({
  steps,
  markers,
  live = false,
  taskId,
  hasAnswer = true,
  stopReason,
  legacyParked = false,
}: TurnProcessProps) {
  const round = roundProcess({
    steps,
    live,
    stopReason,
    hasAnswer,
    legacyParked,
  });
  const [open, setOpen] = useState(live);
  const [thinkingOpen, setThinkingOpen] = useState(false);
  const bodyId = useId();
  const thinkingId = useId();
  // Only a task/round identity change resets the fold. Reasoning can land
  // while the same live round is open; that must not fold what the user
  // expanded (#379 review).
  const thinkingKey = thinkingFoldKey(taskId, steps[0]?.round);

  // Follow the live round: open while it runs, fold once it settles (dsh).
  // A manual toggle in between is respected until the next transition.
  useEffect(() => {
    setOpen(live);
  }, [live]);
  // A replaced record (task switch / refreshed snapshot) starts folded again.
  useEffect(() => {
    setThinkingOpen(false);
  }, [thinkingKey]);

  if (!steps.length) return null;

  const byStep = new Map<number, TraceMarker[]>();
  for (const marker of markers) {
    const index = marker.data.step_index;
    byStep.set(index, [...(byStep.get(index) ?? []), marker]);
  }
  const hasBody = round.hasBody || markers.length > 0;
  const toolSteps = steps
    .map((step) => ({ step, markers: byStep.get(step.index) ?? [] }))
    .filter(
      ({ step, markers: owned }) =>
        step.tool_calls.length > 0 || owned.length > 0
    );

  const facts = [
    round.reasoningChars > 0 ? `思考 ${round.reasoningChars} 字` : "",
    round.toolCount > 0 ? `${round.toolCount} 次工具调用` : "",
  ]
    .filter(Boolean)
    .join(" · ");

  const head = (
    <>
      <span className="shrink-0 text-body text-secondary">{round.label}</span>
      <span
        className="min-w-0 flex-1 truncate text-body text-primary"
        title={round.headline}
      >
        {round.headline}
      </span>
      {facts && (
        <span className="shrink-0 font-mono text-machine tabular-nums text-tertiary">
          {facts}
        </span>
      )}
    </>
  );

  if (!hasBody) {
    return (
      <section aria-label={round.label} className="border-y border-rule">
        <div className="flex items-center gap-2.5 px-1 py-2">
          <span
            aria-hidden="true"
            className={cx("h-1.5 w-1.5 shrink-0 rounded-full", DOT[round.state])}
          />
          {head}
        </div>
      </section>
    );
  }

  return (
    <section aria-label={round.label} className="border-y border-rule">
      <DisclosureHead
        open={open}
        onToggle={() => setOpen((value) => !value)}
        dot={DOT[round.state]}
        controls={mountedControls(open, bodyId)}
      >
        {head}
      </DisclosureHead>

      {open && (
        <div
          id={bodyId}
          className="flex flex-col gap-1.5 pb-2 pl-5 pr-1"
        >
          {round.reasoningChars > 0 && (
            <div className="rounded-well bg-surface-well">
              <button
                type="button"
                aria-expanded={thinkingOpen}
                aria-controls={mountedControls(thinkingOpen, thinkingId)}
                aria-label={thinkingOpen ? "收起本轮思考" : "展开本轮思考"}
                onClick={() => setThinkingOpen((value) => !value)}
                className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-meta text-tertiary"
              >
                <span>思考</span>
                <span className="font-mono text-machine tabular-nums">
                  {round.reasoningChars} 字
                </span>
                <span className="ml-auto text-machine">
                  {thinkingOpen ? "收起" : "展开"}
                </span>
                <Icon
                  name="chevron"
                  size={12}
                  className={cx(
                    "shrink-0 transition-transform duration-150",
                    thinkingOpen && "rotate-180"
                  )}
                />
              </button>
              {thinkingOpen && (
                <p
                  id={thinkingId}
                  className={cx(
                    "max-h-60 overflow-y-auto overscroll-contain whitespace-pre-wrap border-t border-rule px-2 py-2 text-meta text-secondary",
                    LONG_TEXT
                  )}
                >
                  {round.reasoning}
                </p>
              )}
            </div>
          )}

          {toolSteps.map(({ step, markers: owned }) => (
            <div key={step.index} className="flex flex-col gap-1.5">
              {step.tool_calls.map((tc) => (
                <ToolRow key={tc.id} tc={tc} />
              ))}
              {owned.map((marker, i) => (
                <CompressMarker key={i} marker={marker} />
              ))}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
