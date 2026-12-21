import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Markdown } from "./markdown";

/** 结构守卫（D-30 / #258 AC4）：判据 = 去掉 `memo(...)` 包装本测试即红；
 * 不是渲染测试——Node 环境没有 DOM，只核 React 的 exotic 标记。 */
describe("Markdown memo guard", () => {
  it("is a memo component, not a plain function component", () => {
    expect((Markdown as unknown as { $$typeof: symbol }).$$typeof).toBe(
      Symbol.for("react.memo")
    );
  });
});

/** #396: server-render the file-preview policy (no DOM / jsdom needed). */
describe("Markdown strict link policy", () => {
  const render = (source: string) =>
    renderToStaticMarkup(
      createElement(Markdown, { linkPolicy: "strict", children: source })
    );

  it("keeps raw HTML inert instead of injecting it", () => {
    const html = render('<script>alert(1)</script><img src=x onerror=alert(1)>');
    expect(html).not.toContain("<script");
    expect(html.toLowerCase()).not.toContain("onerror");
    expect(html).not.toContain("<img");
  });

  it("renders http(s) links as new-tab anchors with noopener noreferrer", () => {
    const html = render("[docs](https://example.com/docs)");
    expect(html).toContain('href="https://example.com/docs"');
    expect(html).toContain('target="_blank"');
    expect(html).toContain('rel="noopener noreferrer"');
  });

  it("keeps script and relative links as plain text", () => {
    const script = render("[x](javascript:alert(1))");
    expect(script).not.toContain("<a ");
    expect(script).not.toContain("javascript:");
    expect(script).toContain("x");

    const relative = render("[other](./other.md)");
    expect(relative).not.toContain("<a ");
    expect(relative).toContain("other");
  });

  it("allows only http(s) markdown images and falls back to alt text", () => {
    const remote = render("![chart](https://example.com/chart.png)");
    expect(remote).toContain("<img");
    expect(remote).toContain('src="https://example.com/chart.png"');
    expect(remote.toLowerCase()).toContain('referrerpolicy="no-referrer"');

    const data = render("![chart](data:image/png;base64,AAAA)");
    expect(data).not.toContain("<img");
    expect(data).toContain("chart");

    const relative = render("![chart](./chart.png)");
    expect(relative).not.toContain("<img");
    expect(relative).toContain("chart");
  });
});