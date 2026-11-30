import { useCallback, useEffect, useRef, useState } from "react";
import { apiErrorText, getTaskSnapshot, putMode, sendMessage } from "../api/client";
import {
  APPROVE_PLAN_MESSAGE,
  runApprovePlan,
  type ApprovePhase,
  type ApprovePlanDeps,
} from "../lib/approvePlan";
import { BACKEND_UNREACHABLE } from "../lib/copy";
import { useTaskStore } from "../store/taskStore";
import type { Task } from "../types";

/**
 * The approval action is two existing requests, not a new backend route:
 * `PUT /mode {build}` then `POST /messages {input: "按计划开始执行"}`.
 *
 * A failed message send is recoverable and never retried automatically. The
 * task is refreshed instead: a RUNNING snapshot means the response was lost
 * after the server accepted it; an INTERRUPTED build-mode snapshot is the
 * half-success the pane offers "重试发送" for.
 */
export function useApprovePlan(task: Task) {
  const [phase, setPhase] = useState<ApprovePhase>("idle");
  const [retryPending, setRetryPending] = useState(false);
  const [error, setError] = useState("");
  const upsertTask = useTaskStore((s) => s.upsertTask);
  const setTaskMode = useTaskStore((s) => s.setTaskMode);
  const setAuthExpired = useTaskStore((s) => s.setAuthExpired);
  const taskIdRef = useRef(task.id);
  taskIdRef.current = task.id;
  // The phase state disables the button on the next render; this ref closes
  // the same-tick double-click window before that render happens.
  const runningRef = useRef(false);

  useEffect(() => {
    setPhase("idle");
    setRetryPending(false);
    setError("");
  }, [task.id]);

  // Once the task runs, or the user leaves the build-mode park, the pending
  // retry belongs to a state that no longer exists.
  useEffect(() => {
    if (task.status !== "INTERRUPTED" || task.mode !== "build") {
      setRetryPending(false);
      setError("");
    }
  }, [task.status, task.mode]);

  const approve = useCallback(async () => {
    if (runningRef.current || phase !== "idle") return;
    runningRef.current = true;
    const id = task.id;
    const retry = retryPending;
    setError("");
    setPhase(retry ? "send" : "mode");

    try {
      const deps: ApprovePlanDeps = {
        putMode: async () => {
          try {
            const r = await putMode(id, "build");
            return { ok: !!r.data?.ok, detail: apiErrorText(r) };
          } catch {
            return { ok: false, detail: BACKEND_UNREACHABLE };
          }
        },
        sendMessage: async () => {
          try {
            const r = await sendMessage(id, APPROVE_PLAN_MESSAGE);
            return {
              ok: !!r.data?.ok,
              detail: apiErrorText(r),
              task: r.data?.task ?? null,
            };
          } catch {
            return { ok: false, detail: BACKEND_UNREACHABLE, task: null };
          }
        },
        getTask: async () => {
          const r = await getTaskSnapshot(id);
          if (r.status === 401) setAuthExpired("plan", true);
          return { task: r.data };
        },
        onModeChanged: () => {
          // The mode switch already succeeded on the server; mirror just the
          // mode instead of fabricating a full Task snapshot.
          setTaskMode(id, "build");
          if (taskIdRef.current === id) setPhase("send");
        },
      };

      const outcome = await runApprovePlan(deps, retry);
      // The task is keyed by id, so an upsert is safe even if the user moved on.
      if (outcome.kind !== "mode-error" && outcome.task) {
        upsertTask(outcome.task);
      }
      if (taskIdRef.current !== id) return;

      if (outcome.kind === "ok") {
        setRetryPending(false);
      } else if (outcome.kind === "mode-error") {
        setRetryPending(false);
        setError(outcome.message);
      } else {
        setRetryPending(true);
        setError(outcome.message);
      }
    } finally {
      runningRef.current = false;
      if (taskIdRef.current === id) setPhase("idle");
    }
  }, [phase, retryPending, task, setTaskMode, upsertTask, setAuthExpired]);

  return { phase, retryPending, error, approve };
}
