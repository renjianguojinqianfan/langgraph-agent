import { describe, expect, it } from "vitest";
// Vite `?raw` lets the node-env suite verify component wiring without jsdom
// (D-23 / D-24), matching `longContent.test.ts` and `roundProcess.test.ts`.
import source from "./FilePreviewTab.tsx?raw";

/** #396 review guard: release-then-merge requires switching to another file
 * and back to land on the default rendered Markdown view, while same-file
 * re-renders / polling keep the user's choice. Deleting either reset effect
 * makes the checklist item false and this guard red. */
describe("FilePreviewTab markdown view reset guard (#396)", () => {
  it("starts on the rendered view", () => {
    expect(source).toMatch(/useState<MarkdownView>\("rendered"\)/);
  });

  it("resets on file or task change", () => {
    expect(source).toMatch(
      /useEffect\(\(\) => \{\s*setMarkdownView\("rendered"\);\s*\}, \[taskId, path\]\);/
    );
  });

  it("resets when this tab becomes inactive so returning starts rendered", () => {
    expect(source).toMatch(
      /useEffect\(\(\) => \{\s*if \(!active\) setMarkdownView\("rendered"\);\s*\}, \[active\]\);/
    );
  });
});
