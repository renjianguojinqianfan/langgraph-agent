import { create } from "zustand";
import { apiErrorText, getPlugins, putPlugins } from "../api/client";
import type { PluginsData, PluginsSaveRequest } from "../types";

interface PluginsState {
  data: PluginsData | null;
  loading: boolean;
  error: string;
  saving: boolean;
  saveError: string;
  saveNote: string;
  refresh: () => Promise<void>;
  save: (body: PluginsSaveRequest) => Promise<boolean>;
  clearSaveNotes: () => void;
}

function loadFailure(detail: string): string {
  return detail && detail !== "操作失败"
    ? `加载能力配置失败：${detail}`
    : "加载能力配置失败";
}

function saveFailure(detail: string): string {
  if (!detail || detail === "操作失败") return "保存失败";
  return detail.startsWith("保存失败：") ? detail : `保存失败：${detail}`;
}

export const usePluginsStore = create<PluginsState>((set, get) => {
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
        const result = await getPlugins();
        if (gen !== requestGen) return;
        if (get().saving) return;
        if (result.data) {
          set({ data: result.data, error: "" });
        } else {
          set({ error: loadFailure(apiErrorText(result)) });
        }
      } catch {
        if (gen === requestGen) {
          set({ error: "加载能力配置失败：无法连接后台；确认服务在运行后再试。" });
        }
      } finally {
        if (gen === requestGen) set({ loading: false });
      }
    },
    save: async (body) => {
      if (get().saving) return false;
      requestGen += 1;
      set({ saving: true, loading: false, saveError: "", saveNote: "" });
      try {
        const result = await putPlugins(body);
        requestGen += 1;
        if (result.data) {
          set({
            data: result.data,
            error: "",
            saveNote: "能力配置已保存。",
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
    clearSaveNotes: () => set({ saveError: "", saveNote: "" }),
  };
});
