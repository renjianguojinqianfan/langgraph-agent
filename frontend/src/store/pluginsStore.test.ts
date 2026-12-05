import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiResponse, PluginsData } from "../types";

vi.mock("../api/client", () => ({
  apiErrorText: (r: { detail?: string } | null) =>
    r && typeof r.detail === "string" ? r.detail : "操作失败",
  getPlugins: vi.fn(),
  putPlugins: vi.fn(),
}));

import { getPlugins, putPlugins } from "../api/client";
import { usePluginsStore } from "./pluginsStore";

const getPluginsMock = vi.mocked(getPlugins);
const putPluginsMock = vi.mocked(putPlugins);

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

const pluginsData = (restartRequired = false): PluginsData => ({
  presets: [
    { id: "minimal", packages: ["files", "shell"] },
    { id: "research", packages: ["files", "shell", "mcp"] },
    { id: "full", packages: ["files", "shell", "mcp"] },
  ],
  packages: [
    { id: "files", tools: ["read", "write"], connects_mcp: false, affects_subagent_face: false },
    { id: "shell", tools: ["shell"], connects_mcp: false, affects_subagent_face: false },
    { id: "mcp", tools: [], connects_mcp: true, affects_subagent_face: false },
  ],
  saved: { preset: "full", overrides: {} },
  active: {
    preset: "full",
    overrides: {},
    packages: ["files", "shell", "mcp"],
    tools: ["read", "write", "shell"],
  },
  restart_required: restartRequired,
});

function ok(data: PluginsData): ApiResponse<PluginsData> {
  return { code: 0, message: "ok", data };
}

/** A snapshot for the minimal preset (used as the PUT answer). */
function minimalSnapshot(restartRequired: boolean): PluginsData {
  const base = pluginsData(restartRequired);
  return {
    ...base,
    saved: { preset: "minimal", overrides: {} },
    active: {
      preset: "minimal",
      overrides: {},
      packages: ["files", "shell"],
      tools: ["read", "write", "shell"],
    },
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  usePluginsStore.setState({
    data: null,
    loading: false,
    error: "",
    saving: false,
    saveError: "",
    saveNote: "",
  });
});

describe("pluginsStore (#67 P4-2)", () => {
  it("loads the saved + active snapshot", async () => {
    getPluginsMock.mockResolvedValue(ok(pluginsData()));
    await usePluginsStore.getState().refresh();

    const state = usePluginsStore.getState();
    expect(state.data?.active.packages).toEqual(["files", "shell", "mcp"]);
    expect(state.error).toBe("");
    expect(state.loading).toBe(false);
  });

  it("keeps the old snapshot when a refresh fails", async () => {
    getPluginsMock.mockResolvedValue(ok(pluginsData()));
    await usePluginsStore.getState().refresh();

    getPluginsMock.mockResolvedValue({
      code: 1,
      detail: "plugins blew up",
    } as unknown as ApiResponse<PluginsData>);
    await usePluginsStore.getState().refresh();

    const state = usePluginsStore.getState();
    expect(state.data?.saved.preset).toBe("full");
    expect(state.error).toContain("plugins blew up");
    expect(state.loading).toBe(false);
  });

  it("replaces the snapshot with the PUT response and notes a restart", async () => {
    getPluginsMock.mockResolvedValue(ok(pluginsData()));
    await usePluginsStore.getState().refresh();
    putPluginsMock.mockResolvedValue(ok(pluginsData(true)));

    const saved = await usePluginsStore.getState().save({
      preset: "minimal",
      overrides: { mcp: false },
    });

    const state = usePluginsStore.getState();
    expect(saved).toBe(true);
    expect(putPluginsMock).toHaveBeenCalledWith({ preset: "minimal", overrides: { mcp: false } });
    expect(state.data?.restart_required).toBe(true);
    expect(state.saveNote).toContain("已保存");
    expect(state.saveError).toBe("");
    expect(state.saving).toBe(false);
  });

  it("keeps the old data and the server reason when a save fails", async () => {
    getPluginsMock.mockResolvedValue(ok(pluginsData()));
    await usePluginsStore.getState().refresh();
    putPluginsMock.mockResolvedValue({
      code: 1,
      detail: "未知 preset：bogus",
    } as unknown as ApiResponse<PluginsData>);

    const saved = await usePluginsStore.getState().save({ preset: "bogus", overrides: {} });

    const state = usePluginsStore.getState();
    expect(saved).toBe(false);
    expect(state.data?.saved.preset).toBe("full");
    expect(state.saveError).toBe("保存失败：未知 preset：bogus");
    expect(state.saving).toBe(false);
  });

  it("#375: does not double the 保存失败 prefix when the detail already carries it", async () => {
    getPluginsMock.mockResolvedValue(ok(pluginsData()));
    await usePluginsStore.getState().refresh();
    const detail = "保存失败：data/ 不可写；旧文件未被修改（data/plugins.json）。";
    putPluginsMock.mockResolvedValueOnce({
      code: 1,
      detail,
    } as unknown as ApiResponse<PluginsData>);

    const saved = await usePluginsStore.getState().save({ preset: "minimal", overrides: {} });

    let state = usePluginsStore.getState();
    expect(saved).toBe(false);
    expect(state.saveError).toBe(detail);
    expect(state.saveError.match(/保存失败：/g) ?? []).toHaveLength(1);
    expect(state.data?.saved.preset).toBe("full");

    // A retry applies the new snapshot and clears the previous failure.
    putPluginsMock.mockResolvedValueOnce(ok(minimalSnapshot(true)));
    expect(await usePluginsStore.getState().save({ preset: "minimal", overrides: {} })).toBe(true);

    state = usePluginsStore.getState();
    expect(state.saveError).toBe("");
    expect(state.data?.saved.preset).toBe("minimal");
    expect(state.data?.restart_required).toBe(true);
    expect(state.saveNote).toContain("已保存");
  });

  it("#308 M2: a slow GET cannot overwrite a successful PUT", async () => {
    const staleGet = deferred<ApiResponse<PluginsData>>();
    getPluginsMock.mockReturnValueOnce(staleGet.promise);
    putPluginsMock.mockResolvedValue(ok(minimalSnapshot(true)));

    const refreshing = usePluginsStore.getState().refresh(); // starts, pending
    expect(await usePluginsStore.getState().save({ preset: "minimal", overrides: {} })).toBe(true);
    expect(usePluginsStore.getState().data?.saved.preset).toBe("minimal");
    expect(usePluginsStore.getState().data?.restart_required).toBe(true);

    // The old GET resolves after the PUT: it must be discarded entirely.
    staleGet.resolve(ok(pluginsData(false)));
    await refreshing;

    const state = usePluginsStore.getState();
    expect(state.data?.saved.preset).toBe("minimal");
    expect(state.data?.active.packages).toEqual(["files", "shell"]);
    expect(state.data?.restart_required).toBe(true);
    expect(state.loading).toBe(false);
  });

  it("#308 L4: a successful save clears a stale load error", async () => {
    getPluginsMock.mockResolvedValue({
      code: 1,
      detail: "load blew up",
    } as unknown as ApiResponse<PluginsData>);
    await usePluginsStore.getState().refresh();
    expect(usePluginsStore.getState().error).toContain("load blew up");

    putPluginsMock.mockResolvedValue(ok(pluginsData(true)));
    expect(await usePluginsStore.getState().save({ preset: "full", overrides: {} })).toBe(true);

    const state = usePluginsStore.getState();
    expect(state.error).toBe("");
    expect(state.data?.restart_required).toBe(true);
  });

  it("refuses a second save while one is in flight", async () => {
    const pending = deferred<ApiResponse<PluginsData>>();
    putPluginsMock.mockReturnValueOnce(pending.promise);

    const first = usePluginsStore.getState().save({ preset: "minimal", overrides: {} });
    expect(usePluginsStore.getState().saving).toBe(true);
    const second = await usePluginsStore.getState().save({ preset: "full", overrides: {} });
    expect(second).toBe(false);
    expect(putPluginsMock).toHaveBeenCalledTimes(1);

    pending.resolve(ok(pluginsData(true)));
    expect(await first).toBe(true);
    expect(usePluginsStore.getState().saving).toBe(false);
  });

  it("refresh is a no-op while a save is in flight（重试钮禁用有 store 依据）", async () => {
    const pending = deferred<ApiResponse<PluginsData>>();
    putPluginsMock.mockReturnValueOnce(pending.promise);
    const saving = usePluginsStore.getState().save({ preset: "minimal", overrides: {} });

    // Saving owns the snapshot: no GET starts and loading must not flicker.
    await usePluginsStore.getState().refresh();
    expect(getPluginsMock).not.toHaveBeenCalled();
    expect(usePluginsStore.getState().loading).toBe(false);
    expect(usePluginsStore.getState().saving).toBe(true);

    pending.resolve(ok(minimalSnapshot(true)));
    expect(await saving).toBe(true);
    expect(usePluginsStore.getState().saving).toBe(false);
  });
});
