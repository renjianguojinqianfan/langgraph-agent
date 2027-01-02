import { create } from "zustand";
import { SSEvent, Task, TaskMode, TraceMarker } from "../types";
import { currentDir, setDirParam } from "../workspace";
import { isLedgerType } from "../lib/eventLedger";
import { shouldBumpListRevision } from "../lib/requestPlan";
import { applyToTask, mergeSnapshotUnlessStale, mergeStatusSnapshot } from "./reduceTask";

interface TaskState {
  tasks: Task[];
  currentTaskId: string | null;
  detail: Record<string, Task>;
  eventsByTask: Record<string, SSEvent[]>;
  markers: Record<string, TraceMarker[]>;
  historyFilter: "current" | "all";
  workspaceDir: string;
  settingsOpen: boolean;
  listRevision: number;
  listError: string;
  listLoading: boolean;
  detailError: Record<string, string>;
  detailRevision: number;
  authExpired: Record<"list" | "detail" | "plan", boolean>;

  setTasks: (tasks: Task[]) => void;
  setSettingsOpen: (open: boolean) => void;
  setCurrentTask: (id: string | null) => void;
  removeTask: (id: string) => void;
  removeWorkspaceTasks: (workspace: string) => void;
  switchWorkspace: (dir: string) => void;
  upsertTask: (task: Task) => void;
  mergeTaskStatus: (snapshot: Task) => void;
  applyEvent: (ev: SSEvent) => void;
  setHistoryFilter: (filter: "current" | "all") => void;
  setListError: (message: string) => void;
  setListLoading: (loading: boolean) => void;
  retryList: () => void;
  setDetailError: (id: string, message: string) => void;
  retryDetail: () => void;
  setPlanVersion: (id: string, version: number) => void;
  setTaskMode: (id: string, mode: TaskMode) => void;
  setAuthExpired: (source: "list" | "detail" | "plan", expired: boolean) => void;
}

function dropTasks(state: TaskState, ids: Set<string>): Partial<TaskState> {
  const detail = { ...state.detail };
  const eventsByTask = { ...state.eventsByTask };
  const markers = { ...state.markers };
  const detailError = { ...state.detailError };
  for (const id of ids) {
    delete detail[id];
    delete eventsByTask[id];
    delete markers[id];
    delete detailError[id];
  }
  return {
    tasks: state.tasks.filter((task) => !ids.has(task.id)),
    detail,
    eventsByTask,
    markers,
    detailError,
    currentTaskId:
      state.currentTaskId && ids.has(state.currentTaskId)
        ? null
        : state.currentTaskId,
    listRevision: state.listRevision + 1,
  };
}

export const useTaskStore = create<TaskState>((set) => ({
  tasks: [],
  currentTaskId: null,
  detail: {},
  eventsByTask: {},
  markers: {},
  historyFilter: "current",
  workspaceDir: currentDir() ?? "",
  settingsOpen: false,
  listRevision: 0,
  listError: "",
  listLoading: true,
  detailError: {},
  detailRevision: 0,
  authExpired: { list: false, detail: false, plan: false },

  setTasks: (tasks) => set({ tasks }),
  setHistoryFilter: (historyFilter) => set({ historyFilter }),
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
  setListError: (listError) => set({ listError }),
  setListLoading: (listLoading) => set({ listLoading }),
  retryList: () => set((state) => ({ listRevision: state.listRevision + 1 })),
  setDetailError: (id, message) =>
    set((state) => {
      const detailError = { ...state.detailError };
      if (message) detailError[id] = message;
      else delete detailError[id];
      return { detailError };
    }),
  retryDetail: () => set((state) => ({ detailRevision: state.detailRevision + 1 })),
  setAuthExpired: (source, expired) =>
    set((state) =>
      state.authExpired[source] === expired
        ? {}
        : { authExpired: { ...state.authExpired, [source]: expired } }
    ),
  setPlanVersion: (id, version) =>
    set((state) => {
      const prev = state.detail[id];
      if (!prev || prev.plan_version === version) return {};
      const next = { ...prev, plan_version: version };
      return {
        detail: { ...state.detail, [id]: next },
        tasks: state.tasks.map((t) => (t.id === id ? next : t)),
      };
    }),

  setTaskMode: (id, mode) =>
    set((state) => {
      const prev = state.detail[id];
      if (!prev || prev.mode === mode) return {};
      const next = { ...prev, mode };
      return {
        detail: { ...state.detail, [id]: next },
        tasks: state.tasks.map((t) => (t.id === id ? next : t)),
      };
    }),

  setCurrentTask: (id) => set({ currentTaskId: id }),

  removeTask: (id) => set((state) => dropTasks(state, new Set([id]))),

  removeWorkspaceTasks: (workspace) =>
    set((state) => {
      const ids = new Set<string>();
      for (const task of state.tasks) {
        if (task.workspace === workspace) ids.add(task.id);
      }
      for (const task of Object.values(state.detail)) {
        if (task.workspace === workspace) ids.add(task.id);
      }
      return dropTasks(state, ids);
    }),

  switchWorkspace: (workspaceDir) => {
    setDirParam(workspaceDir);
    set((state) => ({
      workspaceDir,
      currentTaskId: null,
      listRevision: state.listRevision + 1,
    }));
  },

  upsertTask: (task) =>
    set((state) => {
      const prev = state.detail[task.id];
      const next = prev ? mergeSnapshotUnlessStale(prev, task) : task;
      const detail = { ...state.detail, [task.id]: next };
      if (!state.tasks.some((t) => t.id === task.id)) return { detail };
      return {
        detail,
        tasks: state.tasks.map((t) => (t.id === task.id ? next : t)),
      };
    }),

  mergeTaskStatus: (snapshot) =>
    set((state) => {
      const prev = state.detail[snapshot.id];
      const merged = prev ? mergeStatusSnapshot(prev, snapshot) : snapshot;
      return {
        detail: { ...state.detail, [snapshot.id]: merged },
        tasks: state.tasks.map((t) => (t.id === snapshot.id ? merged : t)),
      };
    }),

  applyEvent: (ev) =>
    set((state) => {
      if (!isLedgerType(ev.type)) return {};
      const id: string | undefined = ev.data?.task_id ?? state.currentTaskId ?? undefined;
      if (!id) return {};
      const existing = state.tasks.find((t) => t.id === id);
      const storedDetail = state.detail[id];
      const next = applyToTask(storedDetail ?? existing, id, ev);

      const detail = next !== storedDetail ? { ...state.detail, [id]: next } : state.detail;
      const tasks =
        existing && next !== existing
          ? state.tasks.map((t) => (t.id === id ? next : t))
          : state.tasks;

      let markers = state.markers;
      if (ev.type === "context_compressed") {
        const marker: TraceMarker = { type: ev.type, ts: ev.ts, data: ev.data };
        const key = `${marker.type}:${JSON.stringify(marker.data)}`;
        const kept = (markers[id] ?? []).filter(
          (m) => `${m.type}:${JSON.stringify(m.data)}` !== key
        );
        markers = { ...markers, [id]: [...kept, marker].slice(-200) };
      }

      // Bounded replay buffer; deduplicated ledger lives in eventLedger.
      const events = state.eventsByTask[id] ?? [];
      const eventsByTask = {
        ...state.eventsByTask,
        [id]: [...events, ev].slice(-500),
      };

      const listRevision =
        ev.type === "task_created" &&
        shouldBumpListRevision(
          state.tasks.map((t) => t.id),
          id
        )
          ? state.listRevision + 1
          : state.listRevision;

      return { detail, tasks, markers, eventsByTask, listRevision };
    }),
}));
