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

function snapshot(
  overrides: Partial<RuntimeSettingsData> = {}
): RuntimeSettingsData {
  return {
    max_steps: 15,
    source: "env",
    context_token_budget: 64000,
    context_token_budget_override: null,
    context_token_budget_source: "env",
    context_compress_strategy: "truncate",
    context_compress_strategy_source: "env",
    ...overrides,
  };
}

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
    getMock.mockResolvedValue(ok(snapshot()));

    await useRuntimeSettingsStore.getState().refresh();

    const state = useRuntimeSettingsStore.getState();
    expect(state.data).toEqual(snapshot());
    expect(state.error).toBe("");
    expect(state.loading).toBe(false);
  });

  it("save replaces the snapshot and marks next-round effect", async () => {
    getMock.mockResolvedValue(ok(snapshot()));
    putMock.mockResolvedValue(ok(snapshot({ max_steps: 30, source: "file" })));
    await useRuntimeSettingsStore.getState().refresh();

    const saved = await useRuntimeSettingsStore.getState().save({
      max_steps: 30,
    });

    expect(saved).toBe(true);
    expect(putMock).toHaveBeenCalledWith({ max_steps: 30 });
    const state = useRuntimeSettingsStore.getState();
    expect(state.data).toEqual(snapshot({ max_steps: 30, source: "file" }));
    expect(state.saveNote).toContain("下一轮");
    expect(state.saving).toBe(false);
  });

  it("passes an override patch through unchanged (#377)", async () => {
    getMock.mockResolvedValue(ok(snapshot()));
    putMock.mockResolvedValue(
      ok(
        snapshot({
          context_token_budget: 80000,
          context_token_budget_override: 80000,
          context_token_budget_source: "file",
        })
      )
    );
    await useRuntimeSettingsStore.getState().refresh();

    const saved = await useRuntimeSettingsStore.getState().save({
      context_token_budget_override: 80000,
    });

    expect(saved).toBe(true);
    expect(putMock).toHaveBeenCalledWith({
      context_token_budget_override: 80000,
    });
    expect(
      useRuntimeSettingsStore.getState().data?.context_token_budget_source
    ).toBe("file");
  });

  it("passes context_compress_strategy through unchanged (#394)", async () => {
    getMock.mockResolvedValue(ok(snapshot()));
    putMock.mockResolvedValue(
      ok(
        snapshot({
          context_compress_strategy: "summarize",
          context_compress_strategy_source: "file",
          source: "file",
        })
      )
    );
    await useRuntimeSettingsStore.getState().refresh();

    const saved = await useRuntimeSettingsStore.getState().save({
      context_compress_strategy: "summarize",
    });

    expect(saved).toBe(true);
    expect(putMock).toHaveBeenCalledWith({
      context_compress_strategy: "summarize",
    });
    expect(
      useRuntimeSettingsStore.getState().data?.context_compress_strategy
    ).toBe("summarize");
    expect(
      useRuntimeSettingsStore.getState().data?.context_compress_strategy_source
    ).toBe("file");
  });

  it("failed save keeps the old snapshot and exposes a readable error", async () => {
    getMock.mockResolvedValue(ok(snapshot()));
    putMock.mockResolvedValue({
      code: 1,
      detail: "max_steps 必须 >= 1",
    } as unknown as ApiResponse<RuntimeSettingsData>);
    await useRuntimeSettingsStore.getState().refresh();

    const saved = await useRuntimeSettingsStore.getState().save({
      max_steps: 0,
    });

    const state = useRuntimeSettingsStore.getState();
    expect(saved).toBe(false);
    expect(state.data).toEqual(snapshot());
    expect(state.saveError).toBe("保存失败：max_steps 必须 >= 1");
    expect(state.saving).toBe(false);
  });

  it("does not repeat the 保存失败： prefix when the server detail already has one (#371)", async () => {
    const detail =
      "保存失败：[WinError 5] 拒绝访问；旧文件未被修改（data/runtime.json）。修法：确认 data/ 可写 / 磁盘空间后重试。";
    getMock.mockResolvedValue(ok(snapshot()));
    putMock.mockResolvedValue({
      code: 1,
      detail,
    } as unknown as ApiResponse<RuntimeSettingsData>);
    await useRuntimeSettingsStore.getState().refresh();

    const saved = await useRuntimeSettingsStore.getState().save({
      max_steps: 30,
    });

    const state = useRuntimeSettingsStore.getState();
    expect(saved).toBe(false);
    expect(state.saveError).toBe(detail);
    expect(state.saveError.match(/保存失败：/g)).toHaveLength(1);
    expect(state.data).toEqual(snapshot());
    expect(state.saving).toBe(false);
  });

  it("keeps the old snapshot after a prefixed failure and applies the retried save (#371)", async () => {
    getMock.mockResolvedValue(ok(snapshot()));
    putMock
      .mockResolvedValueOnce({
        code: 1,
        detail: "保存失败：磁盘只读；旧文件未被修改。",
      } as unknown as ApiResponse<RuntimeSettingsData>)
      .mockResolvedValueOnce(
        ok(snapshot({ max_steps: 30, source: "file" }))
      );
    await useRuntimeSettingsStore.getState().refresh();

    await expect(
      useRuntimeSettingsStore.getState().save({ max_steps: 30 })
    ).resolves.toBe(false);
    expect(useRuntimeSettingsStore.getState().data).toEqual(snapshot());

    await expect(
      useRuntimeSettingsStore.getState().save({ max_steps: 30 })
    ).resolves.toBe(true);
    const state = useRuntimeSettingsStore.getState();
    expect(state.data).toEqual(snapshot({ max_steps: 30, source: "file" }));
    expect(state.saveError).toBe("");
    expect(state.saveNote).toContain("下一轮");
    expect(state.saving).toBe(false);
  });
});
