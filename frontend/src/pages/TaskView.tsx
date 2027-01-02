import { useCallback, useEffect, useRef, useState } from "react";
import { TaskRail } from "../components/rail/TaskRail";
import { TaskPanel } from "../components/TaskPanel";
import { DashTabs } from "../components/dash/DashTabs";
import { IconButton } from "../components/ui/Button";
import {
  changeTabId,
  closeChangeTab,
  closeFileTab,
  fileTabId,
  fileTabPath,
  openChangeTab,
  openFileTab,
  tabAfterClosing,
  tabAfterClosingChange,
  type DashTab,
} from "../lib/dashTabs";
import { getTask, getTaskSnapshot, listTasksSnapshot } from "../api/client";
import { useIsRightDrawer, useRailStatic } from "../lib/breakpoints";
import { drawerView, type DrawerSide } from "../lib/drawer";
import { useDrawerFocus } from "../hooks/useDrawerFocus";
import { useSSE } from "../hooks/useSSE";
import { useModelStore } from "../store/modelStore";
import { needsStatusRefetch } from "../store/reduceTask";
import { useTaskStore } from "../store/taskStore";
import { useChangesReviewStore } from "../store/changesReviewStore";
import { SSEvent } from "../types";
import { cx } from "../lib/cx";
import {
  detailLoadFailure,
  detailLoadState,
  listLoadOutcome,
} from "../lib/failureStates";
import { isParked } from "../lib/taskState";
import { shouldRefetchParked } from "../lib/requestPlan";
import { OPEN_TASK_RAIL_EVENT } from "../lib/railEvents";

export function TaskView() {
  const currentTaskId = useTaskStore((s) => s.currentTaskId);
  const detail = useTaskStore((s) =>
    currentTaskId ? s.detail[currentTaskId] : undefined
  );
  const applyEvent = useTaskStore((s) => s.applyEvent);
  const mergeTaskStatus = useTaskStore((s) => s.mergeTaskStatus);
  const upsertTask = useTaskStore((s) => s.upsertTask);
  const setTasks = useTaskStore((s) => s.setTasks);
  const setListError = useTaskStore((s) => s.setListError);
  const setListLoading = useTaskStore((s) => s.setListLoading);
  const setDetailError = useTaskStore((s) => s.setDetailError);
  const setAuthExpired = useTaskStore((s) => s.setAuthExpired);
  const detailRevision = useTaskStore((s) => s.detailRevision);
  const historyFilter = useTaskStore((s) => s.historyFilter);
  const workspaceDir = useTaskStore((s) => s.workspaceDir);
  const refreshModels = useModelStore((s) => s.refresh);
  const listRevision = useTaskStore((s) => s.listRevision);
  const [dash, setDash] = useState<{
    tab: DashTab;
    files: string[];
    changes: number[];
    changePaths: Record<string, string>;
  }>({
    tab: "files",
    files: [],
    changes: [],
    changePaths: {},
  });
  const [traceOpen, setTraceOpen] = useState(false);
  const railStatic = useRailStatic();
  const isLeftDrawer = !railStatic;
  const isRightDrawer = useIsRightDrawer();
  const [open, setOpen] = useState<DrawerSide | null>(null);
  const railRef = useRef<HTMLElement>(null);
  const dashRef = useRef<HTMLElement>(null);
  const mainRef = useRef<HTMLElement>(null);
  const skipNavRef = useRef<HTMLElement>(null);
  const prevStatusRef = useRef<{ id: string; status: string } | null>(null);
  const view = drawerView({
    leftNarrow: isLeftDrawer,
    rightNarrow: isRightDrawer,
    open,
    traceOpen,
  });
  const railInert = isLeftDrawer && view.justify !== "left";
  const dashInert = isRightDrawer && view.justify !== "right";

  const containerRef = view.justify === "right" ? dashRef : railRef;
  const inertTargets =
    view.justify === "left"
      ? [mainRef, dashRef, skipNavRef]
      : view.justify === "right"
        ? [mainRef, railRef, skipNavRef]
        : [];
  useDrawerFocus({
    active: view.justify !== null,
    containerRef,
    inertTargets,
    backgroundInert: view.backgroundInert,
    edges: [
      { ref: railRef, inert: railInert },
      { ref: dashRef, inert: dashInert },
    ],
    onClose: () => setOpen(null),
  });

  useEffect(() => {
    if (view.closeOnWiden || view.closeForTrace) setOpen(null);
  }, [view.closeOnWiden, view.closeForTrace]);

  useEffect(() => {
    const openRail = () => {
      if (isLeftDrawer) setOpen("left");
    };
    window.addEventListener(OPEN_TASK_RAIL_EVENT, openRail);
    return () => window.removeEventListener(OPEN_TASK_RAIL_EVENT, openRail);
  }, [isLeftDrawer]);

  useEffect(() => {
    refreshModels();
  }, [refreshModels]);

  useEffect(() => {
    let cancelled = false;
    const dir = historyFilter === "all" ? "all" : workspaceDir || "current";
    setListLoading(true);
    listTasksSnapshot(50, dir)
      .then((r) => {
        if (cancelled) return;
        const outcome = listLoadOutcome(r.status, r.data?.tasks ?? null);
        if (outcome.ok) {
          setTasks(outcome.tasks);
          setListError("");
          setAuthExpired("list", false);
        } else {
          setListError(outcome.error);
          setAuthExpired("list", outcome.authExpired);
        }
      })
      .finally(() => {
        if (!cancelled) setListLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    setTasks,
    setListError,
    setListLoading,
    setAuthExpired,
    historyFilter,
    listRevision,
    currentTaskId,
    workspaceDir,
  ]);

  const statusRefetched = useRef<Set<string>>(new Set());
  const onEvent = useCallback(
    (ev: SSEvent) => {
      applyEvent(ev);
      const state = useTaskStore.getState();
      const id = ev.data?.task_id ?? state.currentTaskId ?? undefined;
      if (!id) return;
      const task = state.detail[id];
      if (!task || !needsStatusRefetch(task, ev)) return;
      if (statusRefetched.current.has(id)) return;
      statusRefetched.current.add(id);
      getTask(id)
        .then((r) => {
          if (r.data) mergeTaskStatus(r.data);
        })
        .catch(() => {});
    },
    [applyEvent, mergeTaskStatus]
  );

  useSSE(currentTaskId, onEvent);

  useEffect(() => {
    if (!currentTaskId) return;
    let cancelled = false;
    getTaskSnapshot(currentTaskId)
      .then((r) => {
        if (cancelled) return;
        const state = detailLoadState(r.status, r.data !== null);
        if (state === "ready" && r.data) {
          setDetailError(currentTaskId, "");
          setAuthExpired("detail", false);
          upsertTask(r.data);
          prevStatusRef.current = { id: currentTaskId, status: r.data.status };
        } else {
          setDetailError(currentTaskId, detailLoadFailure(state, r.status));
          setAuthExpired("detail", state === "auth");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [currentTaskId, upsertTask, setDetailError, setAuthExpired, detailRevision]);

  const status = detail?.status;
  useEffect(() => {
    if (!currentTaskId || !status) return;
    const prevStatus = prevStatusRef.current;
    prevStatusRef.current = { id: currentTaskId, status };
    if (!shouldRefetchParked(prevStatus, currentTaskId, status)) return;
    getTask(currentTaskId)
      .then((r) => {
        if (r.data) upsertTask(r.data);
      })
      .catch(() => {});
  }, [currentTaskId, status, detail?.final_answer, upsertTask]);

  useEffect(() => {
    setTraceOpen(false);
    useChangesReviewStore.getState().clearAll();
    setDash((current) => ({
      files: [],
      changes: [],
      changePaths: {},
      tab:
        fileTabPath(current.tab) !== null ||
        current.tab.startsWith("change:")
          ? "files"
          : current.tab,
    }));
  }, [currentTaskId]);

  const openFile = useCallback((path: string) => {
    setDash((current) => ({
      ...current,
      files: openFileTab(current.files, path),
      tab: fileTabId(path),
    }));
    setOpen("right");
  }, []);

  const closeFile = useCallback((path: string) => {
    setDash((current) => ({
      ...current,
      files: closeFileTab(current.files, path),
      tab: tabAfterClosing(current.files, path, current.tab),
    }));
  }, []);

  const openChanges = useCallback(
    (round: number, path?: string) => {
      if (!currentTaskId) return;
      const id = changeTabId(currentTaskId, round);
      setDash((current) => ({
        ...current,
        tab: id,
        changes: openChangeTab(current.changes, round),
        changePaths: path
          ? { ...current.changePaths, [id]: path }
          : current.changePaths,
      }));
      setOpen("right");
    },
    [currentTaskId]
  );

  const closeChanges = useCallback(
    (round: number) => {
      if (!currentTaskId) return;
      setDash((current) => {
        const id = changeTabId(currentTaskId, round);
        const changePaths = { ...current.changePaths };
        delete changePaths[id];
        return {
          ...current,
          changes: closeChangeTab(current.changes, round),
          changePaths,
          tab: tabAfterClosingChange(
            current.changes,
            round,
            current.tab,
            currentTaskId
          ),
        };
      });
    },
    [currentTaskId]
  );

  const selectChangeFile = useCallback((tabId: string, path: string) => {
    setDash((current) => ({
      ...current,
      changePaths: { ...current.changePaths, [tabId]: path },
    }));
  }, []);

  const changeTab = useCallback((tab: DashTab) => {
    setDash((current) => ({ ...current, tab }));
  }, []);

  const task = currentTaskId ? detail ?? null : null;
  const loadError = useTaskStore((s) =>
    currentTaskId ? (s.detailError[currentTaskId] ?? "") : ""
  );
  // A failed selected snapshot must not become the new-task face.
  const loading = !!currentTaskId && !task && !loadError;

  return (
    <div
      className="relative flex h-full min-h-0 bg-surface-page text-primary"
      style={{
        paddingTop: "env(safe-area-inset-top)",
        paddingLeft: "env(safe-area-inset-left)",
        paddingRight: "env(safe-area-inset-right)",
        paddingBottom: "env(safe-area-inset-bottom)",
      }}
    >
      {task && !traceOpen && (
        <nav ref={skipNavRef} aria-label="跳到对话记录">
          <a
            href="#conversation"
            className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-50 focus:rounded-control focus:bg-surface-sheet focus:px-3 focus:py-1.5 focus:text-meta focus:text-primary"
          >
            跳到对话记录
          </a>
        </nav>
      )}

      <aside
        id="task-rail"
        ref={railRef}
        aria-label={view.justify === "left" ? "任务列表" : "任务历史"}
        role={view.justify === "left" ? "dialog" : undefined}
        aria-modal={view.justify === "left" ? true : undefined}
        className={cx(
          "w-[264px] shrink-0 bg-surface-column border-r border-rule",
          "max-[860px]:fixed max-[860px]:inset-y-0 max-[860px]:left-0 max-[860px]:z-30 max-[860px]:w-[264px] max-[860px]:max-w-[80vw] max-[860px]:transition-transform max-[860px]:duration-[220ms] max-[860px]:ease-[cubic-bezier(.32,.72,0,1)]",
          open === "left" ? "max-[860px]:translate-x-0" : "max-[860px]:-translate-x-full"
        )}
      >
        {view.justify === "left" && (
          <div className="flex shrink-0 justify-end border-b border-rule px-2 py-2">
            <IconButton
              type="button"
              aria-label="关闭任务列表"
              icon="close"
              onClick={() => setOpen(null)}
            />
          </div>
        )}
        <TaskRail />
      </aside>

      <main ref={mainRef} className="relative flex min-h-0 min-w-0 flex-1 flex-col">
        {isLeftDrawer && !traceOpen && (
          <IconButton
            type="button"
            aria-label="打开任务列表"
            aria-controls="task-rail"
            aria-expanded={open === "left"}
            icon="panel"
            onClick={() => setOpen((v) => (v === "left" ? null : "left"))}
            className="absolute left-3 top-3 z-20"
          />
        )}
        <div
          className={cx(
            "mx-auto flex h-full w-full min-h-0 flex-col",
            traceOpen ? "" : "max-w-[760px]"
          )}
        >
          <TaskPanel
            task={task}
            loadError={loadError}
            loading={loading}
            rightOpen={open === "right"}
            onToggleRight={() => setOpen((v) => (v === "right" ? null : "right"))}
            rightDrawer={isRightDrawer && !traceOpen}
            onOpenPlan={() => {
              changeTab("plan");
              setOpen("right");
            }}
            onOpenChanges={openChanges}
            traceOpen={traceOpen}
            onCloseTrace={() => setTraceOpen(false)}
          />
        </div>
      </main>

      <aside
        id="task-dash"
        ref={dashRef}
        aria-label={view.justify === "right" ? "工作区与文件" : "工作区"}
        role={view.justify === "right" ? "dialog" : undefined}
        aria-modal={view.justify === "right" ? true : undefined}
        className={cx(
          "w-[420px] shrink-0 bg-surface-column border-l border-rule",
          "max-[1180px]:fixed max-[1180px]:inset-y-0 max-[1180px]:right-0 max-[1180px]:z-30 max-[1180px]:w-[420px] max-[1180px]:max-w-[calc(100vw_-_2rem)] max-[1180px]:transition-transform max-[1180px]:duration-[220ms] max-[1180px]:ease-[cubic-bezier(.32,.72,0,1)]",
          open === "right" ? "max-[1180px]:translate-x-0" : "max-[1180px]:translate-x-full"
        )}
      >
        {view.justify === "right" && (
          <div className="flex shrink-0 justify-end border-b border-rule px-2 py-2">
            <IconButton
              type="button"
              aria-label="关闭工作区"
              icon="close"
              onClick={() => setOpen(null)}
            />
          </div>
        )}
        <DashTabs
          task={task}
          tab={dash.tab}
          fileTabs={dash.files}
          changeTabs={dash.changes}
          changeSelection={dash.changePaths}
          visible={!dashInert}
          rowRef={dashRef}
          onTabChange={changeTab}
          onOpenFile={openFile}
          onCloseFile={closeFile}
          onCloseChange={closeChanges}
          onSelectChangeFile={selectChangeFile}
          onOpenTrace={() => setTraceOpen(true)}
        />
      </aside>

      {view.overlayVisible && (
        <button
          type="button"
          aria-label="关闭侧栏"
          aria-hidden="true"
          tabIndex={-1}
          className="fixed inset-0 z-20 bg-black/50"
          onClick={() => setOpen(null)}
        />
      )}
    </div>
  );
}
