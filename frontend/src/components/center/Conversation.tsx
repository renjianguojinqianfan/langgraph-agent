import type { Task } from "../../types";
import { groupMarkers } from "../../lib/markers";
import { isPlanNotice, splitRounds, stepsForRound } from "../../lib/rounds";
import {
  answersWithoutSystemClosing,
  isLegacyParked,
  isStepBudgetParked,
  resolveRoundStopReason,
  roundIncompleteMessage,
  roundSystemClosing,
} from "../../lib/stopReason";
import { useTaskStore } from "../../store/taskStore";
import { AnswerSheet } from "./AnswerSheet";
import { ChangeCard } from "./ChangeCard";
import { CompressMarker } from "./CompressMarker";
import { FailureBlock } from "./FailureBlock";
import { IncompleteNotice } from "./IncompleteNotice";
import { PlanAnchor } from "./PlanAnchor";
import { TurnProcess } from "./TurnProcess";
import { UserBubble } from "./UserBubble";

interface ConversationProps {
  task: Task;
  onOpenPlan?: () => void;
  /** #343: open the review tab for one round (optionally on a file). */
  onOpenChanges?: (round: number, path?: string) => void;
  /** #364a: the current/latest step-budget park can resume via the existing API. */
  onResume?: () => void;
  resumePending?: boolean;
  resumeError?: string;
}

export function Conversation({
  task,
  onOpenPlan,
  onOpenChanges,
  onResume,
  resumePending = false,
  resumeError = "",
}: ConversationProps) {
  const rounds = splitRounds(task.conversation);
  const markers = useTaskStore((s) => s.markers[task.id] ?? []);
  // Ownership is resolved once here; each block receives only its own markers.
  const { byStep, loose } = groupMarkers(markers, task.steps);
  const empty =
    rounds.length === 0 && task.steps.length === 0 && loose.length === 0;
  const running = task.status === "RUNNING";

  return (
    <div
      id="conversation"
      tabIndex={-1}
      role="region"
      aria-label="对话记录"
      className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-4"
    >
      <div className="flex flex-col gap-4">
        {empty && (
          <p className="text-body text-tertiary">
            还没有内容。在下方描述一个任务开始。
          </p>
        )}

        {rounds.map((round, i) => {
          const roundSteps = stepsForRound(task.steps, round.index);
          const roundMarkers = roundSteps.flatMap((step) => byStep.get(step.index) ?? []);
          const last = i === rounds.length - 1;
          const live = running && last;
          // #395: historical rounds read only their turns. The latest round is
          // empty when FAILED; when INTERRUPTED it prefers a non-empty
          // Task.stop_reason and falls back to turns only when the task field
          // is empty. Never infer from the "未完成：" text prefix.
          const stopReason = resolveRoundStopReason(round, last, task);
          const incomplete = !live && stopReason === "step_budget";
          const resumable = incomplete && last && isStepBudgetParked(task);
          const legacyParked =
            last &&
            isLegacyParked(
              task,
              roundSteps[roundSteps.length - 1]?.status
            );
          const closing = incomplete
            ? roundSystemClosing(round, task, last)
            : "";
          const answers = incomplete
            ? answersWithoutSystemClosing(round.answers, closing)
            : round.answers;
          return (
            <div key={round.index} className="flex flex-col gap-3">
              <UserBubble text={round.user.content} skills={round.user.skills} />
              {roundSteps.length > 0 && (
                <TurnProcess
                  steps={roundSteps}
                  markers={roundMarkers}
                  live={live}
                  taskId={task.id}
                  hasAnswer={answers.length > 0}
                  stopReason={stopReason}
                  legacyParked={legacyParked}
                />
              )}
              {incomplete && (
                <IncompleteNotice
                  message={roundIncompleteMessage(round, task, last)}
                  pending={resumable && resumePending}
                  error={resumable ? resumeError : ""}
                  onResume={resumable ? onResume : undefined}
                  showResume={resumable}
                />
              )}
              {answers.map((turn, j) =>
                isPlanNotice(turn.content) ? (
                  <div key={j} className="px-1 text-meta text-tertiary">
                    {turn.content}
                  </div>
                ) : (
                  <AnswerSheet key={j} content={turn.content} />
                )
              )}
              {/* #343: the card belongs to a finished round; the live round
                  must not advertise a half-captured change set. */}
              {!live && onOpenChanges && (
                <ChangeCard
                  taskId={task.id}
                  round={round.index}
                  onOpenChanges={onOpenChanges}
                />
              )}
            </div>
          );
        })}

        {rounds.length > 0 && onOpenPlan && (
          <PlanAnchor task={task} onOpenPlan={onOpenPlan} />
        )}

        {loose.length > 0 && (
          <section aria-label="上下文压缩记录" className="flex flex-col">
            {loose.map((marker, i) => (
              <CompressMarker key={i} marker={marker} />
            ))}
          </section>
        )}

        <FailureBlock task={task} />
      </div>
    </div>
  );
}
