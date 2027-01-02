export type MarkdownViewMode = "rendered" | "source";

export interface MarkdownViewState {
  readonly taskId: string;
  readonly path: string;
  readonly active: boolean;
  readonly mode: MarkdownViewMode;
}

export function initialMarkdownViewState(
  taskId: string,
  path: string,
  active: boolean
): MarkdownViewState {
  return { taskId, path, active, mode: "rendered" };
}

export function transitionMarkdownView(
  state: MarkdownViewState,
  next: { taskId: string; path: string; active: boolean }
): MarkdownViewState {
  if (state.taskId !== next.taskId || state.path !== next.path || !next.active) {
    return { ...next, mode: "rendered" };
  }
  if (state.active === next.active) {
    return state;
  }
  return { ...next, mode: state.mode };
}
