import { describe, expect, it } from "vitest";
import { summarize, TYPE_META } from "./traceEvents";

describe("skills_injected trace presentation / #404", () => {
  it("belongs to task filtering and counting", () => {
    expect(TYPE_META.skills_injected).toMatchObject({
      label: "技能注入",
      category: "task",
    });
  });

  it("summarizes names and retained bytes", () => {
    expect(summarize({
      type: "skills_injected",
      data: { skills: [{ name: "alpha", bytes: 12 }, { name: "beta", bytes: 8 }] },
    })).toBe("alpha, beta · 20 字节");
  });

  it("truncates long name lists", () => {
    const summary = summarize({
      type: "skills_injected",
      data: { skills: ["alpha", "beta", "gamma"].map((name) => ({ name, bytes: 1 })) },
    });
    expect(summary).toBe("alpha, beta 等 · 3 字节");
  });
});
