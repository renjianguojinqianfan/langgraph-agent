import { describe, expect, it } from "vitest";
import {
  initialMarkdownViewState,
  transitionMarkdownView,
  type MarkdownViewState,
} from "./markdownView";

function chooseSource(state: MarkdownViewState): MarkdownViewState {
  return { ...state, mode: "source" };
}

describe("markdown view state transitions", () => {
  it("starts on the rendered view", () => {
    expect(initialMarkdownViewState("t1", "a.md", true).mode).toBe("rendered");
  });

  it("resets to rendered when path changes after user chose source", () => {
    const s1 = chooseSource(initialMarkdownViewState("t1", "a.md", true));
    const s2 = transitionMarkdownView(s1, { taskId: "t1", path: "b.md", active: true });
    expect(s2.mode).toBe("rendered");
    expect(s2.path).toBe("b.md");
  });

  it("resets to rendered when task changes on the same path", () => {
    const s1 = chooseSource(initialMarkdownViewState("t1", "a.md", true));
    const s2 = transitionMarkdownView(s1, { taskId: "t2", path: "a.md", active: true });
    expect(s2.mode).toBe("rendered");
    expect(s2.taskId).toBe("t2");
  });

  it("resets when tab becomes inactive and stays rendered on return", () => {
    const s1 = chooseSource(initialMarkdownViewState("t1", "a.md", true));
    const inactive = transitionMarkdownView(s1, { taskId: "t1", path: "a.md", active: false });
    expect(inactive.mode).toBe("rendered");
    const back = transitionMarkdownView(inactive, { taskId: "t1", path: "a.md", active: true });
    expect(back.mode).toBe("rendered");
  });

  it("keeps source choice on same-file polling or re-renders without state churn", () => {
    const s1 = chooseSource(initialMarkdownViewState("t1", "a.md", true));
    const polled = transitionMarkdownView(s1, { taskId: "t1", path: "a.md", active: true });
    expect(polled.mode).toBe("source");
    expect(polled).toBe(s1);
  });

  it("lands on rendered after switching away and back to the same file", () => {
    let s = chooseSource(initialMarkdownViewState("t1", "a.md", true));
    s = transitionMarkdownView(s, { taskId: "t1", path: "b.md", active: true });
    s = transitionMarkdownView(s, { taskId: "t1", path: "a.md", active: true });
    expect(s.mode).toBe("rendered");
  });

  it("does not clobber explicit view toggles during same-file sync", () => {
    let s = initialMarkdownViewState("t1", "a.md", true);
    s = chooseSource(s);
    s = transitionMarkdownView(s, { taskId: "t1", path: "a.md", active: true });
    expect(s.mode).toBe("source");
    s = { ...s, mode: "rendered" };
    s = transitionMarkdownView(s, { taskId: "t1", path: "a.md", active: true });
    expect(s.mode).toBe("rendered");
  });

  it("keeps inactive tabs on rendered across repeated syncs", () => {
    const s1 = transitionMarkdownView(
      chooseSource(initialMarkdownViewState("t1", "a.md", true)),
      { taskId: "t1", path: "a.md", active: false }
    );
    const s2 = transitionMarkdownView(s1, { taskId: "t1", path: "a.md", active: false });
    expect(s2.mode).toBe("rendered");
  });
});
