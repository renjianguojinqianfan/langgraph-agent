import type {
  PluginActive,
  PluginConfigured,
  PluginPackageInfo,
  PluginPresetInfo,
  PluginsSaveRequest,
} from "../types";

export type OverrideState = "follow" | "on" | "off";

export const PRESET_LABELS: Record<string, string> = {
  minimal: "最小",
  research: "研究",
  full: "完整",
};

export function presetLabel(id: string): string {
  return PRESET_LABELS[id] ?? id;
}

export function presetPackages(
  presets: readonly PluginPresetInfo[],
  presetId: string
): string[] {
  return presets.find((preset) => preset.id === presetId)?.packages ?? [];
}

export function overrideState(
  overrides: Record<string, boolean>,
  packageId: string
): OverrideState {
  const value = overrides[packageId];
  if (value === true) return "on";
  if (value === false) return "off";
  return "follow";
}

export interface PluginsDraft {
  preset: string;
  states: Record<string, OverrideState>;
}

export function pluginsDraftFrom(
  saved: PluginConfigured,
  packages: readonly PluginPackageInfo[]
): PluginsDraft {
  const states: Record<string, OverrideState> = {};
  for (const pkg of packages) states[pkg.id] = overrideState(saved.overrides, pkg.id);
  return { preset: saved.preset, states };
}

export function buildPluginsPayload(draft: PluginsDraft): PluginsSaveRequest {
  const overrides: Record<string, boolean> = {};
  for (const [packageId, state] of Object.entries(draft.states)) {
    if (state === "on") overrides[packageId] = true;
    else if (state === "off") overrides[packageId] = false;
  }
  return { preset: draft.preset, overrides };
}

export function changePreset(draft: PluginsDraft, preset: string): PluginsDraft {
  return { ...draft, preset };
}

export function setOverride(
  draft: PluginsDraft,
  packageId: string,
  state: OverrideState
): PluginsDraft {
  return { ...draft, states: { ...draft.states, [packageId]: state } };
}

export function pluginsDirty(
  saved: PluginConfigured,
  draft: PluginsDraft
): boolean {
  if (draft.preset !== saved.preset) return true;
  const draftOverrides = buildPluginsPayload(draft).overrides;
  for (const packageId of Object.keys(saved.overrides)) {
    if (!(packageId in draft.states)) return true;
  }
  const savedIds = Object.keys(saved.overrides);
  const draftIds = Object.keys(draftOverrides);
  if (savedIds.length !== draftIds.length) return true;
  return draftIds.some(
    (packageId) => saved.overrides[packageId] !== draftOverrides[packageId]
  );
}

export function shouldAdoptSnapshot(
  base: PluginConfigured | null,
  draft: PluginsDraft | null
): boolean {
  if (!draft || !base) return true;
  return !pluginsDirty(base, draft);
}

/** The backend owns preset/override resolution; this checks active membership only. */
export function effectivePackageEnabled(
  activePackages: readonly string[],
  packageId: string
): boolean {
  return activePackages.includes(packageId);
}

export interface ActiveFaceSummary {
  packageCount: number;
  toolCount: number;
  summary: string;
}

export function activeFaceSummary(
  active: Pick<PluginActive, "packages" | "tools">
): ActiveFaceSummary {
  const packageCount = active.packages.length;
  const toolCount = active.tools.length;
  return {
    packageCount,
    toolCount,
    summary: `${packageCount} 个能力包 · ${toolCount} 个工具`,
  };
}

export function restartNotice(restartRequired: boolean): string {
  return restartRequired
    ? "已保存的配置与当前生效面不同；重启后台后生效。"
    : "当前生效面与已保存配置一致，无需重启。";
}

export function packageBadges(pkg: PluginPackageInfo): string[] {
  const badges = [`${pkg.tools.length} 个工具`];
  if (pkg.connects_mcp) badges.push("连接 MCP");
  if (pkg.affects_subagent_face) badges.push("影响子代理面");
  return badges;
}
