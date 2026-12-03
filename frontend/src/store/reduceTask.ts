import { SSEvent, StepRecord, SubTask, Task, ToolCallRecord } from "../types";

/**
 * S8 (#334): the explicit revision every merge decision reads.
 *
 * `round` and `step` are the conversation round (#265) and the cumulative
 * step index. `step` is null on task-level events (a park belongs to the
 * whole round, not one step). The step-array LENGTH is deliberately not part
 * of this type: an array that grew by replaying older steps is not newer.
 */
export interface TaskRevision {
  round: number;
  step: number | null;
  plan_version: number | null;
}

/** Revision of an authoritative task snapshot (0/0 for an empty shell). */
export function taskRevision(task: Task): TaskRevision {
  let round = 0;
  let step = 0;
  for (const record of task.steps) {
    if (record.round > round) round = record.round;
    if (record.index > step) step = record.index;
  }
  return { round, step, plan_version: task.plan_version ?? 0 };
}

/** Revision carried by one SSE event; null when the frame predates S8. */
export function eventRevision(ev: SSEvent): TaskRevision | null {
  const d = ev.data as Record<string, unknown> | null | undefined;
  if (!d || typeof d !== "object") return null;
  const round = typeof d.round === "number" ? d.round : null;
  const step = typeof d.step === "number" ? d.step : null;
  const planVersion =
    typeof d.plan_version === "number" ? d.plan_version : null;
  if (round === null && step === null && planVersion === null) return null;
  return { round: round ?? 0, step, plan_version: planVersion };
}

/** True when `candidate` provably predates `live` (round first, then step). */
export function isOlderRevision(
  candidate: TaskRevision,
  live: TaskRevision
): boolean {
  if (candidate.round !== live.round) return candidate.round < live.round;
  return candidate.step !== null && candidate.step < (live.step ?? 0);
}

/** A replayed frame from an older round/step must not touch live state. */
function isStaleEvent(task: Task, ev: SSEvent): boolean {
  const revision = eventRevision(ev);
  if (!revision || revision.round <= 0) return false;
  return isOlderRevision(revision, taskRevision(task));
}

function makeStep(index: number, round: number): StepRecord {
  return {
    index,
    round,
    thought: "",
    tool_calls: [],
    status: "running",
  };
}

function emptyTask(id: string): Task {
  return {
    id,
    title: "",
    user_input: "",
    workspace: "",
    model: "",
    status: "PENDING",
    mode: "build",
    steps: [],
    plan_version: 0,
    conversation: [],
    final_answer: "",
    stop_reason: "",
    error: null,
    created_at: "",
    updated_at: "",
    subtasks: [],
  };
}

function ensureStep(task: Task, index: number, round: number): Task {
  if (task.steps.some((s) => s.index === index)) return task;
  const steps = [...task.steps, makeStep(index, round)].sort((a, b) => a.index - b.index);
  return { ...task, steps };
}

function findCallOwner(steps: StepRecord[], id: string): StepRecord | undefined {
  return steps.find((s) => s.tool_calls.some((tc) => tc.id === id));
}

/**
 * Apply a single SSE event to a task snapshot. `prev` is the snapshot the store
 * already holds for this task, or `undefined` when it has none yet (#189).
 *
 * A replayed `task_created` may only seed a missing snapshot; once a snapshot
 * exists it is authoritative, so the replay must not downgrade status or title.
 */
export function applyToTask(
  prev: Task | undefined,
  id: string,
  ev: SSEvent
): Task {
  if (ev.type === "task_created") {
    if (prev) return prev;
    return {
      ...emptyTask(id),
      id: ev.data.task_id ?? id,
      title: ev.data.title ?? "",
      status: ev.data.status ?? "PENDING",
    };
  }

  const task = prev ?? emptyTask(id);
  // S8: a replayed frame from an older round/step is history, not news. The
  // guards below still handle same-round replays (terminal steps, settled
  // tool calls); this one covers the cross-round case the array order cannot.
  const staleFrame = isStaleEvent(task, ev);
  switch (ev.type) {
    case "step_start": {
      if (staleFrame) return task;
      // The current protocol always carries the 1-based round (ADR 0013
      // decision 1): a frame without one is malformed, not an old record, so
      // there is no round to fabricate — the REST snapshot owns the step.
      if (typeof ev.data.round !== "number") return task;
      const round = ev.data.round;
      const t = ensureStep(task, ev.data.index, round);
      const steps = t.steps.map((s) => {
        if (s.index !== ev.data.index) return s;
        // #300/#265 replay guard: the task snapshot is authoritative, but an
        // SSE reconnect replays the bus buffer (step_start included). A
        // replayed start must not downgrade a step the snapshot already
        // settled (done/failed) back to "running", nor overwrite its thought
        // (the backend copies the answer into the final step's thought).
        const terminal = s.status === "done" || s.status === "failed";
        return {
          ...s,
          round,
          thought: terminal ? s.thought : (ev.data.thought ?? s.thought),
          status: terminal ? s.status : "running",
        };
      });
      return { ...t, steps };
    }
    case "tool_call": {
      if (staleFrame) return task;
      const rec = ev.data as ToolCallRecord;
      // Replay guard (P5-1 manual test): a reconnect replays the bus buffer
      // onto a REST snapshot that already carries these calls. Attribute the
      // call to the step that already owns its id — appending it to the last
      // step doubled the counts there and flipped that settled step back to
      // "running" (the round header then read 执行中).
      const owner = findCallOwner(task.steps, rec.id);
      if (owner) {
        const steps = task.steps.map((s) => {
          if (s !== owner) return s;
          const tool_calls = s.tool_calls.map((tc) =>
            // The snapshot may already hold the settled result; a replayed
            // dispatch frame must not walk output/status back to pending.
            tc.id === rec.id ? { ...rec, ...tc } : tc
          );
          return { ...s, tool_calls };
        });
        return { ...task, steps };
      }
      // A call no step has seen yet is live: it belongs to the step currently
      // streaming. (Replay of an older call is caught by the owner branch.)
      // Without any step there is no round to attribute it to — no fabricated
      // stub; the authoritative snapshot carries the call (#265 / ADR 0013).
      if (!task.steps.length) return task;
      // Same terminal guard as step_start: when the snapshot already settled
      // the last step, a buffered call that outran the snapshot must not flip
      // that step — and the round header — back to "running".
      const steps = [...task.steps];
      const lastIdx = steps.length - 1;
      const last = steps[lastIdx];
      const terminal = last.status === "done" || last.status === "failed";
      steps[lastIdx] = {
        ...last,
        tool_calls: [...last.tool_calls, rec],
        status: terminal ? last.status : "running",
      };
      return { ...task, steps };
    }
    case "tool_result": {
      if (staleFrame) return task;
      const rec = ev.data as ToolCallRecord;
      const owner = findCallOwner(task.steps, rec.id);
      if (!owner) return task;
      const steps = task.steps.map((s) => {
        if (s !== owner) return s;
        return {
          ...s,
          tool_calls: s.tool_calls.map((tc) => {
            if (tc.id !== rec.id) return tc;
            // Snapshot authority: only a call still pending takes the frame.
            // A replayed / partial result must not overwrite a settled record.
            if (tc.status !== "pending") return tc;
            return {
              ...tc,
              output: rec.output,
              status: rec.status,
              error: rec.error,
            };
          }),
        };
      });
      return { ...task, steps };
    }
    case "subtask_start":
    case "subtask_result":
    case "subtask_failed": {
      const data = ev.data as {
        subtask_id?: string;
        name?: string;
        status?: string;
        summary?: string;
        artifacts?: string[];
        error?: string;
      };
      const subtaskId = data.subtask_id;
      if (!subtaskId) return task;

      const list = task.subtasks ?? [];
      const existing = list.find((s) => s.subtask_id === subtaskId);
      const base: SubTask = existing ?? {
        subtask_id: subtaskId,
        name: data.name ?? "",
        status: "pending",
        summary: "",
        artifacts: [],
      };
      const next: SubTask = { ...base };
      if (data.name !== undefined) next.name = data.name;

      if (ev.type === "subtask_start") {
        next.status = data.status ?? "running";
        next.summary = "";
        next.artifacts = [];
        next.error = null;
      } else if (ev.type === "subtask_result") {
        next.status = data.status ?? "completed";
        if (data.summary !== undefined) next.summary = data.summary;
        if (data.artifacts !== undefined) next.artifacts = data.artifacts;
      } else {
        next.status = "failed";
        if (data.error !== undefined) next.error = data.error;
      }

      const subtasks = existing
        ? list.map((s) => (s.subtask_id === subtaskId ? next : s))
        : [...list, next];
      return { ...task, subtasks };
    }
    case "final_answer": {
      // An old round's answer is not the current answer — even when the text
      // is identical (the same-text multi-round case). Replay of the current
      // round is handled by the sibling checks below.
      if (staleFrame) return task;
      // The conversation itself is refreshed from REST when the round parks
      // (see TaskView): appending here would duplicate every turn whenever the
      // SSE buffer is replayed on reconnect.
      const answer = ev.data.answer ?? task.final_answer;
      // D-38/D-40: the event carries the redacted reasoning; attach it to the
      // step that just produced the answer so the collapsed "思考" block is
      // available without waiting for the parked snapshot (the snapshot stays
      // authoritative and replaces this on reload). Empty / absent reasoning
      // adds nothing — non-thinking models must not get an empty block.
      const reasoning =
        typeof ev.data.reasoning === "string" ? ev.data.reasoning : "";
      const lastStep = task.steps[task.steps.length - 1];
      const lastReasoning =
        lastStep && typeof lastStep.reasoning === "string" ? lastStep.reasoning : "";
      // #300 MEDIUM-1: SSE reconnect replays the bus buffer, so an old round's
      // final_answer can arrive after the next round already opened a step.
      // Only a *new* answer can own the current last step; a missing step or
      // an existing different reasoning on that step is stale — never attach.
      // S8: an event carrying the live round's revision may legitimately
      // repeat the previous round's text (two rounds answering the same way);
      // only a frame without revision falls back to the answer-equality replay
      // test.
      const revision = eventRevision(ev);
      const currentRevision =
        revision !== null &&
        revision.round > 0 &&
        !isOlderRevision(revision, taskRevision(task));
      const stale =
        !reasoning ||
        !lastStep ||
        (answer === task.final_answer && !currentRevision) ||
        lastReasoning !== "";
      if (stale) {
        return { ...task, final_answer: answer };
      }
      const last = task.steps.length - 1;
      const steps = task.steps.map((step, index) =>
        index === last ? { ...step, reasoning } : step
      );
      return { ...task, steps, final_answer: answer };
    }
    case "task_failed":
      if (staleFrame) return task;
      return {
        ...task,
        status: "FAILED",
        stop_reason: "",
        error: ev.data.error ?? task.error,
      };
    case "task_interrupted": {
      // A replayed park from round N must not stop the round N+1 already
      // streaming (the reconnect buffer outlives a continuation).
      if (staleFrame) return task;
      const reason = ev.data?.stop_reason;
      return typeof reason === "string"
        ? {
            ...task,
            status: "INTERRUPTED",
            stop_reason: reason as Task["stop_reason"],
          }
        : { ...task, status: "INTERRUPTED" };
    }
    case "task_resumed":
      // A continuation started (this tab or another one): the task is running.
      if (staleFrame) return task;
      return { ...task, status: "RUNNING", stop_reason: "" };
    default:
      return task;
  }
}

/**
 * #189: a status refetch merges these fields only. The REST snapshot may lag the
 * live stream, so replacing the whole detail would wipe fresher steps /
 * conversation. Direction: snapshot → prev, status fields only.
 *
 * S8: the snapshot's explicit revision decides whether its status may land.
 * A late answer from an older round/step never walks the live status back.
 * The one exception is a still-PENDING shell: a status answer with an older
 * step cannot overwrite settled state, but it is still the only source that
 * can show the worker started before the next event arrives.
 */
export function mergeStatusSnapshot(prev: Task, snapshot: Task): Task {
  if (isOlderRevision(taskRevision(snapshot), taskRevision(prev))) {
    if (prev.status === "PENDING" && snapshot.status === "RUNNING") {
      return {
        ...prev,
        status: "RUNNING",
        updated_at: snapshot.updated_at,
      };
    }
    return prev;
  }
  return {
    ...prev,
    status: snapshot.status,
    stop_reason: snapshot.stop_reason ?? prev.stop_reason,
    error: snapshot.error,
    updated_at: snapshot.updated_at,
  };
}

/**
 * #256: apply a refetched snapshot without letting a late one wipe the live
 * stream. S8 replaces the old step-count proxy with the explicit revision:
 * a snapshot whose highest `(round, step)` is behind the live detail is
 * provably older — even when its array happens to be longer because an old
 * step was reinserted. Its steps / conversation / subtasks / final answer
 * (and the status that came with them, #189) lose to the live detail; every
 * other field stays snapshot-authoritative.
 *
 * The plan version is the one field both branches take with `max`: it only
 * ever grows on the server, and an in-flight GET requested across a save can
 * come back with the pre-save version at an equal step count — replacing
 * wholesale there walked a saved v5 back to v1 (复审 AC4 相等步数分支).
 *
 * vs `mergeStatusSnapshot`: that one keeps prev wholesale and takes three
 * status fields (the #189 status-only refetch); this one takes the snapshot
 * wholesale unless it is provably stale.
 */
export function mergeSnapshotUnlessStale(prev: Task, snapshot: Task): Task {
  const plan_version = Math.max(prev.plan_version, snapshot.plan_version);
  const live = isOlderRevision(taskRevision(snapshot), taskRevision(prev));
  if (!live) return { ...snapshot, plan_version };
  return {
    ...snapshot,
    steps: prev.steps,
    conversation: prev.conversation,
    subtasks: prev.subtasks,
    final_answer: prev.final_answer,
    // A saved plan version lives on the task; a stale snapshot would walk it
    // back and the next save would start from the wrong version (AC4).
    plan_version,
    status: prev.status,
    stop_reason: prev.stop_reason,
    error: prev.error,
  };
}

/**
 * #189: SSE can outrun the REST snapshot (still PENDING while steps already
 * stream). Callers refetch once per task when this returns true.
 */
export function needsStatusRefetch(task: Task, ev: SSEvent): boolean {
  return ev.type === "step_start" && task.status === "PENDING";
}
