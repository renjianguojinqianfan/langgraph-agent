import { describe, expect, it } from "vitest";
import { parseMaxSteps, runtimeSourceLabel } from "./runtimeSettings";

describe("#364b runtime settings helpers", () => {
  it("accepts positive integers, including large values (no invented upper bound)", () => {
    expect(parseMaxSteps("1")).toEqual({ ok: true, value: 1 });
    expect(parseMaxSteps(" 42 ")).toEqual({ ok: true, value: 42 });
    expect(parseMaxSteps("100000")).toEqual({ ok: true, value: 100000 });
  });

  it("rejects empty, zero, negative, fractional and non-numeric values", () => {
    for (const raw of ["", "   ", "0", "-1", "1.5", "abc"]) {
      expect(parseMaxSteps(raw).ok).toBe(false);
    }
  });

  it("labels all three effective sources", () => {
    expect(runtimeSourceLabel("file")).toContain("文件");
    expect(runtimeSourceLabel("env")).toContain("环境变量");
    expect(runtimeSourceLabel("default")).toBe("默认值");
  });
});
