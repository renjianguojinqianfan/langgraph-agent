import { create } from "zustand";
import {
  apiErrorText,
  getRuntimeSettings,
  putRuntimeSettings,
} from "../api/client";
import type { RuntimeSettingsData, RuntimeSettingsPatch } from "../types";

interface RuntimeSettingsState {
  data: RuntimeSettingsData | null;
  loading: boolean;
  error: string;
  saving: boolean;
  saveError: string;
  saveNote: string;
  refresh: () => Promise<void>;
  save: (patch: RuntimeSettingsPatch) => Promise<boolean>;
  clearNotes: () => void;
}

function loadFailure(detail: string): string {
  return detail && detail !== "操作失败"
    ? `加载运行设置失败：${detail}`
    : "加载运行设置失败";
}

function saveFailure(detail: string): string {
  if (!detail || detail === "操作失败") return "保存失败";
  // #371: RuntimeSettingsWriteError already carries the user-facing prefix.
  return detail.startsWith("保存失败：") ? detail : `保存失败：${detail}`;
}

/**
 * #364b: the settings "运行" section's server state. GET/PUT both return the
 * effective value + source; a failed save keeps the old snapshot and never
 * pretends the value changed.
 */
export const useRuntimeSettingsStore = create<RuntimeSettingsState>((set, get) => {
  // Same generation guard as pluginsStore (#308 M2): a save invalidates an
  // in-flight refresh, and refresh refuses to start while a save is running.
  let requestGen = 0;

  return {
    data: null,
    loading: false,
    error: "",
    saving: false,
    saveError: "",
    saveNote: "",
    refresh: async () => {
      if (get().saving) return;
      const gen = ++requestGen;
      set({ loading: true });
      try {
        const result = await getRuntimeSettings();
        if (gen !== requestGen || get().saving) return;
        if (result.data) {
          set({ data: result.data, error: "" });
        } else {
          set({ error: loadFailure(apiErrorText(result)) });
        }
      } catch {
        if (gen === requestGen) {
          set({ error: "加载运行设置失败：无法连接后台；确认服务在运行后再试。" });
        }
      } finally {
        if (gen === requestGen) set({ loading: false });
      }
    },
    save: async (patch) => {
      if (get().saving) return false;
      requestGen += 1;
      set({ saving: true, loading: false, saveError: "", saveNote: "" });
      try {
        const result = await putRuntimeSettings(patch);
        requestGen += 1;
        if (result.data) {
          set({
            data: result.data,
            error: "",
            saveNote: "运行设置已保存；下一轮生效。",
          });
          return true;
        }
        set({ saveError: saveFailure(apiErrorText(result)) });
        return false;
      } catch {
        requestGen += 1;
        set({ saveError: "保存失败：无法连接后台；确认服务在运行后再试。" });
        return false;
      } finally {
        set({ saving: false });
      }
    },
    clearNotes: () => set({ saveError: "", saveNote: "" }),
  };
});
