
import type { Task } from "../types";

export type HistoryListState = "error" | "loading" | "empty" | "rows";

export function historyListState(input: {
  error: string;
  loading: boolean;
  rows: number;
  visible: number;
}): HistoryListState {
  if (input.rows === 0) {
    if (input.error) return "error";
    if (input.loading) return "loading";
    return "empty";
  }
  return input.visible === 0 ? "empty" : "rows";
}

export function listBannerVisible(error: string, state: HistoryListState): boolean {
  return !!error && state !== "error";
}

export function listEmptyTitle(rows: number): string {
  return rows > 0 ? "没有匹配的任务" : "这里还没有任务";
}

export type ListLoadOutcome =
  | { ok: true; tasks: Task[] }
  | { ok: false; error: string; authExpired: boolean };

export function listLoadOutcome(status: number, tasks: Task[] | null): ListLoadOutcome {
  if (status >= 200 && status < 300 && tasks) return { ok: true, tasks };
  return { ok: false, error: listLoadFailure(status), authExpired: status === 401 };
}

export function listLoadFailure(status: number): string {
  switch (status) {
    case 0:
      return "无法连接后台；确认服务在运行后再试。";
    case 401:
      return "登录已失效；重新登录后再试。";
    default:
      return status >= 200 && status < 300
        ? "任务列表响应异常；请重试。"
        : `任务列表读取失败（HTTP ${status}）。`;
  }
}

export type DetailLoadState =
  | "ready"
  | "missing"
  | "auth"
  | "unreachable"
  | "server"
  | "bad-response";

export function detailLoadState(status: number, hasData: boolean): DetailLoadState {
  if (status >= 200 && status < 300) return hasData ? "ready" : "bad-response";
  if (status === 404) return "missing";
  if (status === 401) return "auth";
  if (status === 0) return "unreachable";
  return "server";
}

export function detailLoadFailure(state: DetailLoadState, status = 0): string {
  switch (state) {
    case "missing":
      return "任务不存在或已被删除。";
    case "auth":
      return "登录已失效；重新登录后再试。";
    case "unreachable":
      return "无法连接后台；确认服务在运行后再试。";
    case "server":
      return `服务端出错（HTTP ${status}）；稍后重试。`;
    case "bad-response":
      return "任务响应异常；请重试。";
    default:
      return "";
  }
}

export type PlanLoadState = "ready" | "error";

export function planLoadState(status: number): PlanLoadState {
  return status >= 200 && status < 300 ? "ready" : "error";
}

export function planLoadFailure(status: number, detail?: string): string {
  switch (status) {
    case 0:
      return "无法连接后台；确认服务在运行后重试。";
    case 401:
      return "登录已失效；重新登录后再试。";
    case 404:
      return "任务不存在或已被删除。";
    case 409:
      return detail?.trim()
        ? `计划文件无法读取：${detail.trim()}`
        : "计划文件无法读取；请稍后重试，若持续失败查看服务端日志。";
    default:
      return status >= 200 && status < 300
        ? "计划响应异常；请重试。"
        : `计划读取失败（HTTP ${status}）。`;
  }
}

export function filesLoadFailure(status: number, detail?: string): string {
  switch (status) {
    case 0:
      return "无法连接后台；确认服务在运行后点「重试」。（切换页签/重新打开任务也会重新加载）";
    case 401:
      return "登录已失效；重新登录后再点「重试」。";
    case 404:
      return "任务不存在或已被删除；返回任务列表重新选择。";
    case 409:
      return "任务工作区不存在；检查任务目录是否还在，或切回存在的目录/新建任务。";
    case 400:
      return "文件列表请求非法（路径越界或参数错误）；核对任务工作区后点「重试」。";
    case 415:
      return "响应内容类型不受支持；点「重试」，若持续失败查看服务端日志。";
    default:
      return status >= 200 && status < 300
        ? "文件列表响应异常；点「重试」。（切换页签/重新打开任务也会重新加载）"
        : `文件列表读取失败（HTTP ${status}）${
            detail?.trim() ? `：${detail.trim()}` : ""
          }；点「重试」或查看服务端日志。`;
  }
}

export type FilesPaneState = "error" | "loading" | "empty" | "rows";

export function filesPaneState(input: {
  error: string;
  loading: boolean;
  count: number;
}): FilesPaneState {
  if (input.count > 0) return "rows";
  if (input.error) return "error";
  if (input.loading) return "loading";
  return "empty";
}

export function filesPaneStatusText(state: FilesPaneState, note: string): string {
  if (note) return note;
  void state;
  return "";
}

export type LoginOutcome = "ok" | "wrong-secret" | "unreachable";

export function loginOutcome(status: number, ok: boolean): LoginOutcome {
  if (status === 0) return "unreachable";
  if (status === 401) return "wrong-secret";
  if (status >= 200 && status < 300 && ok) return "ok";
  return "unreachable";
}
