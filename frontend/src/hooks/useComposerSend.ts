import { useCallback, useRef, useState } from "react";
import { apiErrorText, createTask, sendMessage } from "../api/client";
import { clearedDraft, composerView } from "../lib/composerState";
import { BACKEND_UNREACHABLE } from "../lib/copy";
import {
  clearSentSkills,
  isCreatedTaskSwitch,
  skillPayload,
  type SelectedSkill,
} from "../lib/skillCatalog";
import { useTaskStore } from "../store/taskStore";
import type { Task, TaskMode } from "../types";

/** D-32 / #232: owns the draft text, the in-flight flag and the send-failure
 * line, plus the two send-side APIs (createTask / sendMessage). The guard bits
 * come from the same `composerView` the component renders, so the two never
 * disagree about "can this be sent". */
export interface UseComposerSendOptions {
  task: Task | undefined;
  currentTaskId: string | null;
  detailError: string;
  detailAuthExpired: boolean;
  draftMode: TaskMode;
  draftModel: string;
  defaultModelId: string;
}

export function useComposerSend({
  task,
  currentTaskId,
  detailError,
  detailAuthExpired,
  draftMode,
  draftModel,
  defaultModelId,
}: UseComposerSendOptions) {
  const [text, setText] = useState("");
  const [skills, setSkills] = useState<SelectedSkill[]>([]);
  const [busy, setBusy] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const setCurrent = useTaskStore((s) => s.setCurrentTask);
  const upsert = useTaskStore((s) => s.upsertTask);
  const workspaceDir = useTaskStore((s) => s.workspaceDir);

  const view = composerView({
    task,
    currentTaskId,
    detailError,
    detailAuthExpired,
    text,
    busy,
    sendError,
  });

  /** Switching tasks must not carry a previous conversation's error over. */
  const reset = useCallback(({ preserveSkills = false }: { preserveSkills?: boolean } = {}) => {
    setSendError(null);
    if (!preserveSkills) setSkills([]);
  }, []);

  const createdTaskIdRef = useRef<string | null>(null);
  const markCreatedTask = useCallback((id: string) => {
    // The task-id effect runs after this automatic switch; it must preserve
    // picks made while createTask was in flight.
    createdTaskIdRef.current = id;
  }, []);
  const consumeCreatedTask = useCallback((id: string | null) => {
    const created = isCreatedTaskSwitch(id, createdTaskIdRef.current);
    if (created) createdTaskIdRef.current = null;
    return created;
  }, []);

  const onSubmit = useCallback(async () => {
    const input = text.trim();
    // `canSend` carries the busy / loading / PENDING / RUNNING guards. Enter
    // and the button share this path, so a running task can be typed into but
    // never receives a second message mid-round (#342).
    if (!input || !view.canSend) return;
    setBusy(true);
    setSendError(null);
    const sentSkills = skills;
    try {
      if (!task) {
        const res = await createTask({
          input,
          mode: draftMode,
          workspace: workspaceDir || undefined,
          model: draftModel || defaultModelId || undefined,
          ...skillPayload(sentSkills),
        });
        const id = res.data?.task_id;
        if (id) {
          markCreatedTask(id);
          setCurrent(id);
          // Only clear what was sent: a draft typed while the request was in
          // flight must survive.
          setText((prev) => clearedDraft(prev, input));
          setSkills((prev) => clearSentSkills(prev, sentSkills));
        } else {
          setSendError(apiErrorText(res));
        }
      } else if (view.parked) {
        // #139: one task = one conversation — speaking to a parked task
        // continues it in place (same thread_id / checkpoint). A 409 (no
        // checkpoint, still shutting down, …) must not eat the message: keep
        // the text and show the server's reason.
        const res = await sendMessage(task.id, input, skillPayload(sentSkills).skills);
        if (res.data?.task) {
          upsert(res.data.task);
          setText((prev) => clearedDraft(prev, input));
          setSkills((prev) => clearSentSkills(prev, sentSkills));
        } else {
          setSendError(apiErrorText(res));
        }
      }
    } catch {
      setSendError(`发送失败：${BACKEND_UNREACHABLE}`);
    } finally {
      setBusy(false);
    }
  }, [
    text,
    skills,
    busy,
    view.canSend,
    view.parked,
    task,
    draftMode,
    draftModel,
    defaultModelId,
    workspaceDir,
    setCurrent,
    upsert,
    markCreatedTask,
  ]);

  // The component renders the same view — computed once here so the guard the
  // submit path sees and the matrix the UI renders can never disagree (LOW
  // from PR #295 review: the view used to be built twice).
  return {
    text, setText, skills, setSkills, busy, sendError, reset, consumeCreatedTask, onSubmit, view,
  };
}
