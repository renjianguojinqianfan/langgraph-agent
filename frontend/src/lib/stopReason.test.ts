import { describe, expect, it } from "vitest";
import type { ChatTurn, Task } from "../types";
import {
  answersWithoutSystemClosing,
  asStopReason,
  isLegacyParked,
  isStepBudgetParked,
  resolveRoundStopReason,
  roundIncompleteMessage,
  roundSystemClosing,
  roundTurnStopReason,
  turnStopReason,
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

  it("hides only the current round's synthetic closing from the answer sheet", () => {
    const answers: ChatTurn[] = [
      { role: "assistant", content: "先做了一步" },
      { role: "assistant", content: closing },
    ];
    const kept = answersWithoutSystemClosing(answers, closing);
    expect(kept).toEqual([{ role: "assistant", content: "先做了一步" }]);
    expect(answersWithoutSystemClosing(answers, "另一条回答")).toBe(answers);
  });

  it("roundIncompleteMessage uses the round closing and falls back when empty", () => {
    const parked = { stop_reason: "step_budget" as const, final_answer: "" };
    expect(
      roundIncompleteMessage(
        { answers: [{ role: "assistant", content: closing }] },
        parked,
        false
      )
    ).toBe(closing);
    expect(
      roundIncompleteMessage(
        { answers: [{ role: "assistant", content: closing }] },
        { stop_reason: "step_budget", final_answer: closing },
        true
      )
    ).toBe(closing);
    expect(roundIncompleteMessage({ answers: [] }, parked, false)).toContain(
      "步数上限"
    );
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

describe("#395 ChatTurn 逐轮停因", () => {
  const task = (
    overrides: Partial<Pick<Task, "status" | "stop_reason" | "final_answer">> = {}
  ): Pick<Task, "status" | "stop_reason" | "final_answer"> => ({
    status: "INTERRUPTED",
    stop_reason: "",
    final_answer: "",
    ...overrides,
  });

  it("narrows only the three structured values; legacy/unknown is empty", () => {
    expect(asStopReason("round_end")).toBe("round_end");
    expect(asStopReason("user_stop")).toBe("user_stop");
    expect(asStopReason("step_budget")).toBe("step_budget");
    expect(asStopReason("")).toBe("");
    expect(asStopReason(undefined)).toBe("");
    expect(asStopReason("未完成：")).toBe("");
    expect(turnStopReason(undefined)).toBe("");
    expect(turnStopReason({ stop_reason: "round_end" })).toBe("round_end");
  });

  it("reads the round cause from the opening user turn or closing answer", () => {
    const user = { role: "user" as const, content: "问", stop_reason: "user_stop" as const };
    const answer = { role: "assistant" as const, content: "答", stop_reason: "round_end" as const };
    expect(roundTurnStopReason({ user, answers: [] })).toBe("user_stop");
    expect(
      roundTurnStopReason({
        user: { role: "user", content: "问" },
        answers: [answer],
      })
    ).toBe("round_end");
    expect(
      roundTurnStopReason({
        user: { role: "user", content: "问" },
        answers: [{ role: "assistant", content: "答" }],
      })
    ).toBe("");
  });

  it("historical rounds use their own structured cause, never the latest task field", () => {
    const historical = {
      user: { role: "user" as const, content: "旧问", stop_reason: "step_budget" as const },
      answers: [
        { role: "assistant" as const, content: "未完成：旧收尾", stop_reason: "step_budget" as const },
      ],
    };
    expect(
      resolveRoundStopReason(
        historical,
        false,
        task({ stop_reason: "round_end", final_answer: "新答" })
      )
    ).toBe("step_budget");
    expect(
      resolveRoundStopReason(
        { user: { role: "user", content: "旧问" }, answers: [] },
        false,
        task({ stop_reason: "step_budget" })
      )
    ).toBe("");
  });

  it("latest INTERRUPTED prefers a non-empty Task.stop_reason and falls back to turns when empty", () => {
    const legacyRound = {
      user: { role: "user" as const, content: "问" },
      answers: [],
    };
    expect(
      resolveRoundStopReason(legacyRound, true, task({ stop_reason: "step_budget" }))
    ).toBe("step_budget");
    expect(
      resolveRoundStopReason(
        legacyRound,
        true,
        task({ status: "RUNNING", stop_reason: "step_budget" })
      )
    ).toBe("");
    expect(
      resolveRoundStopReason(
        {
          user: { role: "user", content: "问", stop_reason: "step_budget" },
          answers: [],
        },
        true,
        task({ status: "INTERRUPTED", stop_reason: "user_stop" })
      )
    ).toBe("user_stop");
    expect(
      resolveRoundStopReason(
        {
          user: { role: "user", content: "问", stop_reason: "step_budget" },
          answers: [],
        },
        true,
        task({ status: "INTERRUPTED", stop_reason: "" })
      )
    ).toBe("step_budget");
  });

  it("latest FAILED round never shows a stale turn cause; historical rounds keep theirs", () => {
    const staleRound = {
      user: { role: "user" as const, content: "问", stop_reason: "step_budget" as const },
      answers: [
        {
          role: "assistant" as const,
          content: "旧收尾",
          stop_reason: "step_budget" as const,
        },
      ],
    };
    expect(
      resolveRoundStopReason(
        staleRound,
        true,
        task({ status: "FAILED", stop_reason: "" })
      )
    ).toBe("");
    expect(
      resolveRoundStopReason(
        staleRound,
        false,
        task({ status: "FAILED", stop_reason: "" })
      )
    ).toBe("step_budget");
  });

  it("historical step_budget uses its own closing text and hides it from answers", () => {
    const historicalClosing = "未完成：本轮已达到 3 步上限，尚未产出最终回答。";
    const round = {
      user: { role: "user" as const, content: "旧问", stop_reason: "step_budget" as const },
      answers: [
        { role: "assistant" as const, content: "计划已更新到第 1 版。" },
        {
          role: "assistant" as const,
          content: historicalClosing,
          stop_reason: "step_budget" as const,
        },
      ],
    };
    const current = task({
      stop_reason: "round_end",
      final_answer: "新的回答",
    });
    expect(roundSystemClosing(round, current, false)).toBe(historicalClosing);
    expect(roundIncompleteMessage(round, current, false)).toBe(historicalClosing);
    expect(
      answersWithoutSystemClosing(
        round.answers,
        roundSystemClosing(round, current, false)
      ).map((turn) => turn.content)
    ).toEqual(["计划已更新到第 1 版。"]);
    expect(
      roundIncompleteMessage({ answers: [] }, current, false)
    ).toContain("步数上限");
  });

  it("latest step_budget still reads the current task's final_answer", () => {
    const latest = task({
      stop_reason: "step_budget",
      final_answer: "未完成：本轮已达到 2 步上限，尚未产出最终回答。",
    });
    const round = {
      user: { role: "user" as const, content: "问", stop_reason: "step_budget" as const },
      answers: [
        {
          role: "assistant" as const,
          content: latest.final_answer,
          stop_reason: "step_budget" as const,
        },
      ],
    };
    expect(roundSystemClosing(round, latest, true)).toBe(latest.final_answer.trim());
    expect(roundIncompleteMessage(round, latest, true)).toBe(
      latest.final_answer.trim()
    );
  });
});
