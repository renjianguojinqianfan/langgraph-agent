import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiResponse, RuntimeSettingsData } from "../types";

vi.mock("../api/client", () => ({
  apiErrorText: (r: { detail?: string } | null) =>
    r && typeof r.detail === "string" ? r.detail : "操作失败",
  getRuntimeSettings: vi.fn(),
  putRuntimeSettings: vi.fn(),
}));

import { getRuntimeSettings, putRuntimeSettings } from "../api/client";
import { useRuntimeSettingsStore } from "./runtimeSettingsStore";

const getMock = vi.mocked(getRuntimeSettings);
const putMock = vi.mocked(putRuntimeSettings);

function ok(data: RuntimeSettingsData): ApiResponse<RuntimeSettingsData> {
  return { code: 0, message: "ok", data };
}

beforeEach(() => {
  vi.clearAllMocks();
  useRuntimeSettingsStore.setState({
    data: null,
    loading: false,
    error: "",
    saving: false,
    saveError: "",
    saveNote: "",
  });
});

describe("runtimeSettingsStore (#364b)", () => {
  it("loads effective value and source", async () => {
    getMock.mockResolvedValue(ok({ max_steps: 15, source: "env" }));

    await useRuntimeSettingsStore.getState().refresh();

    const state = useRuntimeSettingsStore.getState();
    expect(state.data).toEqual({ max_steps: 15, source: "env" });
    expect(state.error).toBe("");
    expect(state.loading).toBe(false);
  });

  it("save replaces the snapshot and marks next-round effect", async () => {
    getMock.mockResolvedValue(ok({ max_steps: 15, source: "env" }));
    putMock.mockResolvedValue(ok({ max_steps: 30, source: "file" }));
    await useRuntimeSettingsStore.getState().refresh();

    const saved = await useRuntimeSettingsStore.getState().save(30);

    expect(saved).toBe(true);
    const state = useRuntimeSettingsStore.getState();
    expect(state.data).toEqual({ max_steps: 30, source: "file" });
    expect(state.saveNote).toContain("下一轮");
    expect(state.saving).toBe(false);
  });

  it("failed save keeps the old snapshot and exposes a readable error", async () => {
    getMock.mockResolvedValue(ok({ max_steps: 15, source: "env" }));
    putMock.mockResolvedValue({
      code: 1,
      detail: "max_steps 必须 >= 1",
    } as unknown as ApiResponse<RuntimeSettingsData>);
    await useRuntimeSettingsStore.getState().refresh();

    const saved = await useRuntimeSettingsStore.getState().save(0);

    const state = useRuntimeSettingsStore.getState();
    expect(saved).toBe(false);
    expect(state.data).toEqual({ max_steps: 15, source: "env" });
    expect(state.saveError).toBe("保存失败：max_steps 必须 >= 1");
    expect(state.saving).toBe(false);
  });

  it("does not repeat the 保存失败： prefix when the server detail already has one (#371)", async () => {
    const detail =
      "保存失败：[WinError 5] 拒绝访问；旧文件未被修改（data/runtime.json）。修法：确认 data/ 可写 / 磁盘空间后重试。";
    getMock.mockResolvedValue(ok({ max_steps: 15, source: "env" }));
    putMock.mockResolvedValue({
      code: 1,
      detail,
    } as unknown as ApiResponse<RuntimeSettingsData>);
    await useRuntimeSettingsStore.getState().refresh();

    const saved = await useRuntimeSettingsStore.getState().save(30);

    const state = useRuntimeSettingsStore.getState();
    expect(saved).toBe(false);
    expect(state.saveError).toBe(detail);
    expect(state.saveError.match(/保存失败：/g)).toHaveLength(1);
    expect(state.data).toEqual({ max_steps: 15, source: "env" });
    expect(state.saving).toBe(false);
  });

  it("keeps the old snapshot after a prefixed failure and applies the retried save (#371)", async () => {
    getMock.mockResolvedValue(ok({ max_steps: 15, source: "env" }));
    putMock
      .mockResolvedValueOnce({
        code: 1,
        detail: "保存失败：磁盘只读；旧文件未被修改。",
      } as unknown as ApiResponse<RuntimeSettingsData>)
      .mockResolvedValueOnce(ok({ max_steps: 30, source: "file" }));
    await useRuntimeSettingsStore.getState().refresh();

    await expect(useRuntimeSettingsStore.getState().save(30)).resolves.toBe(false);
    expect(useRuntimeSettingsStore.getState().data).toEqual({ max_steps: 15, source: "env" });

    await expect(useRuntimeSettingsStore.getState().save(30)).resolves.toBe(true);
    const state = useRuntimeSettingsStore.getState();
    expect(state.data).toEqual({ max_steps: 30, source: "file" });
    expect(state.saveError).toBe("");
    expect(state.saveNote).toContain("下一轮");
    expect(state.saving).toBe(false);
  });
});
