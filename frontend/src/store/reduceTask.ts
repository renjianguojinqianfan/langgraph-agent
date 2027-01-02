import { SSEvent, StepRecord, SubTask, SubTaskStatus, Task, ToolCallRecord } from "../types";

export interface TaskRevision {
  round: number;
  step: number | null;
  plan_version: number | null;
}

export function taskRevision(task: Task): TaskRevision {
  let round = 0;
  let step = 0;
  for (const record of task.steps) {
    if (record.round > round) round = record.round;
    if (record.index > step) step = record.index;
  }
  return { round, step, plan_version: task.plan_version ?? 0 };
}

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

export function isOlderRevision(
  candidate: TaskRevision,
  live: TaskRevision
): boolean {
  if (candidate.round !== live.round) return candidate.round < live.round;
  return candidate.step !== null && candidate.step < (live.step ?? 0);
}

/** Replayed frames from an older round/step must not mutate live state. */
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
  const staleFrame = isStaleEvent(task, ev);
  switch (ev.type) {
    case "step_start": {
      if (staleFrame) return task;
      if (typeof ev.data.round !== "number") return task;
      const round = ev.data.round;
      const t = ensureStep(task, ev.data.index, round);
      const steps = t.steps.map((s) => {
        if (s.index !== ev.data.index) return s;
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
      const owner = findCallOwner(task.steps, rec.id);
      if (owner) {
        const steps = task.steps.map((s) => {
          if (s !== owner) return s;
          const tool_calls = s.tool_calls.map((tc) =>
            tc.id === rec.id ? { ...rec, ...tc } : tc
          );
          return { ...s, tool_calls };
        });
        return { ...task, steps };
      }
      if (!task.steps.length) return task;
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
        status?: SubTaskStatus;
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
      if (staleFrame) return task;
      const answer = ev.data.answer ?? task.final_answer;
      const reasoning =
        typeof ev.data.reasoning === "string" ? ev.data.reasoning : "";
      const lastStep = task.steps[task.steps.length - 1];
      const lastReasoning =
        lastStep && typeof lastStep.reasoning === "string" ? lastStep.reasoning : "";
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
      if (staleFrame) return task;
      return { ...task, status: "RUNNING", stop_reason: "" };
    default:
      return task;
  }
}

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

/** Plan versions only grow, including across stale snapshots. */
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
    plan_version,
    status: prev.status,
    stop_reason: prev.stop_reason,
    error: prev.error,
  };
}

export function needsStatusRefetch(task: Task, ev: SSEvent): boolean {
  return ev.type === "step_start" && task.status === "PENDING";
}
