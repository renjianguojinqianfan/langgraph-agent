import { describe, expect, it } from "vitest";
import type { ChatTurn } from "../types";
import {
  answersWithoutSystemClosing,
  isLegacyParked,
  isStepBudgetParked,
  stepBudgetMessage,
} from "./stopReason";

const closing = "未完成：本轮已达到 2 步上限，尚未产出最终回答。";

describe("#364 步数预算停因", () => {
  it("only an INTERRUPTED step_budget task gets the incomplete face", () => {
    expect(
      isStepBudgetParked({ status: "INTERRUPTED", stop_reason: "step_budget" })
    ).toBe(true);
    expect(
      isStepBudgetParked({ status: "RUNNING", stop_reason: "step_budget" })
    ).toBe(false);
    expect(
      isStepBudgetParked({ status: "INTERRUPTED", stop_reason: "user_stop" })
    ).toBe(false);
    expect(isStepBudgetParked({ status: "INTERRUPTED" })).toBe(false);
  });

  it("uses the persisted system closing as the notice body, with a fallback", () => {
    expect(stepBudgetMessage({ final_answer: closing })).toBe(closing);
    expect(stepBudgetMessage({ final_answer: "" })).toContain("步数上限");
  });

  it("hides only the current round's synthetic closing from the answer sheet", () => {
    const answers: ChatTurn[] = [
      { role: "assistant", content: "先做了一步" },
      { role: "assistant", content: closing },
    ];
    const kept = answersWithoutSystemClosing(answers, closing);
    expect(kept).toEqual([{ role: "assistant", content: "先做了一步" }]);
    expect(answersWithoutSystemClosing(answers, "另一条回答")).toBe(answers);
  });

  it("legacy parks with no cause and no answer say 已停下, but failed steps stay 处理失败", () => {
    expect(
      isLegacyParked({
        status: "INTERRUPTED",
        stop_reason: "",
        final_answer: "",
      })
    ).toBe(true);
    expect(
      isLegacyParked(
        { status: "INTERRUPTED", stop_reason: "", final_answer: "" },
        "failed"
      )
    ).toBe(false);
    expect(
      isLegacyParked({
        status: "INTERRUPTED",
        stop_reason: "step_budget",
        final_answer: "",
      })
    ).toBe(false);
  });
});
