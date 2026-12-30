import { compressFaceParts } from "../types";

export type TraceCategory = "all" | "tool" | "compress" | "task" | "model";

export interface TraceMeta {
  label: string;
  badge: string;
  category: TraceCategory;
}

export const TYPE_META: Record<string, TraceMeta> = {
  task_created: {
    label: "任务创建",
    badge: "bg-sky-500/15 text-sky-300 border-sky-500/40",
    category: "task",
  },
  task_resumed: {
    label: "续跑/续说",
    badge: "bg-emerald-500/15 text-emerald-300 border-emerald-500/40",
    category: "task",
  },
  step_start: {
    label: "步骤开始",
    badge: "bg-blue-500/15 text-blue-300 border-blue-500/40",
    category: "task",
  },
  tool_call: {
    label: "工具调用",
    badge: "bg-cyan-500/15 text-cyan-300 border-cyan-500/40",
    category: "tool",
  },
  tool_result: {
    label: "工具结果",
    badge: "bg-teal-500/15 text-teal-300 border-teal-500/40",
    category: "tool",
  },
  context_compressed: {
    label: "上下文压缩",
    badge: "bg-violet-500/15 text-violet-300 border-violet-500/40",
    category: "compress",
  },
  skills_injected: {
    label: "技能注入",
    badge: "bg-green-500/15 text-green-300 border-green-500/40",
    category: "task",
  },
  artifact_created: {
    label: "产物",
    badge: "bg-green-500/15 text-green-300 border-green-500/40",
    category: "task",
  },
  final_answer: {
    label: "最终回答",
    badge: "bg-green-500/15 text-green-300 border-green-500/40",
    category: "task",
  },
  task_failed: {
    label: "失败",
    badge: "bg-red-500/15 text-red-300 border-red-500/40",
    category: "task",
  },
  task_interrupted: {
    label: "停下",
    badge: "bg-amber-500/15 text-amber-300 border-amber-500/40",
    category: "task",
  },
  llm_call: {
    label: "模型调用",
    badge: "bg-indigo-500/15 text-indigo-300 border-indigo-500/40",
    category: "model",
  },
  trace_end: {
    label: "回放结束",
    badge: "bg-slate-500/15 text-slate-300 border-slate-500/40",
    category: "task",
  },
  heartbeat: {
    label: "心跳",
    badge: "bg-slate-500/10 text-slate-400 border-slate-500/30",
    category: "task",
  },
};

interface TraceEventLike {
  type: string;
  data: unknown;
}

/** One-line human summary of an event payload for the collapsed row. */
export function summarize(ev: TraceEventLike): string {
  const d = ev.data as Record<string, unknown> | null | undefined;
  if (!d || typeof d !== "object") return "";
  switch (ev.type) {
    case "tool_call":
    case "tool_result":
      return typeof d.tool_name === "string" ? String(d.tool_name) : "";
    case "context_compressed":
      return `步骤 #${String(d.step_index ?? "?")} ${compressFaceParts(d)}，策略 ${String(
        d.strategy ?? "?"
      )}`;
    case "step_start":
      return `步骤 #${String(d.index ?? "?")}`;
    case "skills_injected": {
      const skills = Array.isArray(d.skills) ? d.skills : [];
      const names = skills
        .map((skill) =>
          skill && typeof skill === "object" && "name" in skill
            ? String(skill.name)
            : ""
        )
        .filter(Boolean);
      const bytes = skills.reduce(
        (total, skill) =>
          total +
          (skill && typeof skill === "object" && "bytes" in skill &&
          typeof skill.bytes === "number"
            ? skill.bytes
            : 0),
        0
      );
      const label = names.length > 2 ? `${names.slice(0, 2).join(", ")} 等` : names.join(", ");
      return `${label || "技能"} · ${bytes} 字节`;
    }
    default:
      return "";
  }
}
