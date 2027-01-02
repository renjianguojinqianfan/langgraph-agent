import type { SkillInfo } from "../types";
import { BACKEND_UNREACHABLE } from "./copy";
import type { SlashToken } from "./slashCommands";

export interface SkillGroupItem {
  name: string;
  description: string;
  layers: string[];
  layerLabel: string;
  enabled: true;
}

export type SkillCatalogPhase = "loading" | "ready" | "error";

export interface SkillCatalogSnapshot {
  phase: SkillCatalogPhase;
  enabled: boolean;
  skills: SkillInfo[];
  error: string;
}

export type SkillGroupStatus =
  | "hidden"
  | "loading"
  | "disabled"
  | "empty"
  | "no-match"
  | "error"
  | "ready";

export interface SkillGroupView {
  status: SkillGroupStatus;
  items: SkillGroupItem[];
  note: string | null;
  canRetry: boolean;
}

const HIDDEN_VIEW: SkillGroupView = {
  status: "hidden",
  items: [],
  note: null,
  canRetry: false,
};

export function dedupeSkills(skills: ReadonlyArray<SkillInfo>): SkillGroupItem[] {
  const byName = new Map<string, SkillGroupItem>();
  for (const skill of skills) {
    const name = skill.name.trim();
    if (!name) continue;
    const description = (skill.description ?? "").trim();
    const existing = byName.get(name);
    if (!existing) {
      byName.set(name, {
        name,
        description,
        layers: layerList([skill.layer]),
        layerLabel: layerLabel([skill.layer]),
        enabled: true,
      });
      continue;
    }
    if (!existing.description && description) existing.description = description;
    if (skill.layer && !existing.layers.includes(skill.layer)) {
      existing.layers.push(skill.layer);
      existing.layerLabel = layerLabel(existing.layers);
    }
  }
  return [...byName.values()];
}

export function layerLabel(layers: ReadonlyArray<string>): string {
  const unique = layerList(layers);
  const ordered = [
    ...unique.filter((layer) => layer === "home"),
    ...unique.filter((layer) => layer === "workspace"),
    ...unique.filter((layer) => layer !== "home" && layer !== "workspace"),
  ];
  return ordered.join(" + ");
}

function layerList(layers: ReadonlyArray<string>): string[] {
  const seen: string[] = [];
  for (const layer of layers) {
    const value = String(layer ?? "").trim();
    if (value && !seen.includes(value)) seen.push(value);
  }
  return seen;
}

export function filterSkills(
  items: ReadonlyArray<SkillGroupItem>,
  query: string
): SkillGroupItem[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [...items];
  return items.filter(
    (item) =>
      item.name.toLowerCase().includes(needle) ||
      item.description.toLowerCase().includes(needle)
  );
}

export function skillReference(name: string): string {
  return `使用技能「${name}」：`;
}

export function insertSkillReference(
  text: string,
  token: SlashToken,
  name: string
): { text: string; caret: number } {
  const before = text.slice(0, token.start);
  const after = text.slice(token.end);
  const reference = skillReference(name);
  return { text: before + reference + after, caret: before.length + reference.length };
}

export interface SelectedSkill {
  id: number;
  name: string;
}

export function addSelectedSkill(
  selected: readonly SelectedSkill[],
  name: string,
  id: number
): SelectedSkill[] {
  const normalized = name.trim();
  return normalized && !selected.some((item) => item.name === normalized)
    ? [...selected, { id, name: normalized }]
    : [...selected];
}

export function isCreatedTaskSwitch(
  currentTaskId: string | null,
  createdTaskId: string | null
): boolean {
  return currentTaskId !== null && currentTaskId === createdTaskId;
}

export function clearSentSkills(
  selected: readonly SelectedSkill[],
  sent: readonly SelectedSkill[]
): SelectedSkill[] {
  const sentIds = new Set(sent.map((item) => item.id));
  return selected.filter((item) => !sentIds.has(item.id));
}

export function skillPayload(selected: readonly SelectedSkill[]): { skills?: string[] } {
  const skills = [...new Set(selected.map((item) => item.name.trim()).filter(Boolean))];
  return skills.length > 0 ? { skills } : {};
}

export function skillCatalogFailure(status: number, detail: string): string {
  const reason =
    status === 0 ? BACKEND_UNREACHABLE : detail.trim() || `HTTP ${status}`;
  return `技能目录读取失败：${reason}`;
}

export function skillGroupView(
  catalog: SkillCatalogSnapshot,
  query: string
): SkillGroupView {
  const filtering = query.trim().length > 0;
  if (catalog.phase === "error") {
    return {
      status: "error",
      items: [],
      note: catalog.error || "技能目录读取失败",
      canRetry: true,
    };
  }
  if (catalog.phase === "loading") {
    return filtering
      ? HIDDEN_VIEW
      : {
          status: "loading",
          items: [],
          note: "正在加载技能…",
          canRetry: false,
        };
  }
  if (!catalog.enabled) {
    return filtering
      ? HIDDEN_VIEW
      : {
          status: "disabled",
          items: [],
          note: "技能能力包已关闭；可在 设置 → 能力 打开",
          canRetry: false,
        };
  }

  const all = dedupeSkills(catalog.skills);
  if (all.length === 0) {
    return filtering
      ? HIDDEN_VIEW
      : {
          status: "empty",
          items: [],
          note: "没有可用技能；在 .agents/skills 放置 SKILL.md",
          canRetry: false,
        };
  }

  const items = filterSkills(all, query);
  if (items.length === 0) {
    return {
      status: "no-match",
      items: [],
      note: "没有匹配的技能",
      canRetry: false,
    };
  }
  return { status: "ready", items, note: null, canRetry: false };
}
