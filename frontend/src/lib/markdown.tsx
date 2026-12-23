import { memo } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { cx } from "./cx";
import { LONG_TEXT } from "./longContent";
import { safeMarkdownHref, safeMarkdownImageSrc } from "./preview";

/** `strict` is the workspace-file policy (#396): only http(s)/mailto links
 * become anchors, unsafe or relative targets stay plain text, and remote
 * images allow http(s) only. The default keeps the answer/plan behaviour. */
export type MarkdownLinkPolicy = "default" | "strict";

type HastNode = { position?: { start?: { line?: number } } };

function headingId(node: unknown, ids?: Map<number, string>): string | undefined {
  const line = (node as HastNode | undefined)?.position?.start?.line;
  return line != null ? ids?.get(line) : undefined;
}

/**
 * Answer / plan body. Raw HTML stays inert (`skipHtml`, no `rehype-raw`) and
 * h1 is remapped to h2 so the task title keeps the page's only h1. `headingIds`
 * pins ids by source line (from `parsePlanToc`) for the plan's table of contents.
 */
function buildComponents(
  headingIds?: Map<number, string>,
  linkPolicy: MarkdownLinkPolicy = "default"
): Components {
  const components: Components = {
    h1: ({ children, node }) => (
      <h2
        id={headingId(node, headingIds)}
        className="mb-2 mt-4 text-title text-primary"
      >
        {children}
      </h2>
    ),
    h2: ({ children, node }) => (
      <h2
        id={headingId(node, headingIds)}
        className="mb-2 mt-4 text-title text-primary"
      >
        {children}
      </h2>
    ),
    h3: ({ children, node }) => (
      <h3
        id={headingId(node, headingIds)}
        className="mb-1.5 mt-3 text-body font-semibold text-primary"
      >
        {children}
      </h3>
    ),
    p: ({ children }) => <p className="my-2 text-body text-primary">{children}</p>,
    ul: ({ children }) => (
      <ul className="my-2 list-disc pl-5 text-body text-primary [&>li+li]:mt-0.5">
        {children}
      </ul>
    ),
    ol: ({ children }) => (
      <ol className="my-2 list-decimal pl-5 text-body text-primary [&>li+li]:mt-0.5">
        {children}
      </ol>
    ),
    li: ({ children }) => <li className="pl-0.5">{children}</li>,
    blockquote: ({ children }) => (
      <blockquote className="my-2 border-l-2 border-rule-strong pl-3 text-body text-secondary">
        {children}
      </blockquote>
    ),
    a: ({ children, href }) => {
      if (linkPolicy === "strict") {
        const safe = safeMarkdownHref(href);
        if (!safe) return <span>{children}</span>;
        return (
          <a
            href={safe}
            target="_blank"
            rel="noopener noreferrer"
            className="text-signal-now underline underline-offset-2"
          >
            {children}
          </a>
        );
      }
      return (
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          className="text-signal-now underline underline-offset-2"
        >
          {children}
        </a>
      );
    },
    pre: ({ children }) => (
      <pre className="my-2 max-h-[420px] overflow-auto rounded-well bg-surface-well p-3 font-mono text-code text-secondary">
        {children}
      </pre>
    ),
    code: ({ className, children }) => (
      <code
        className={
          className
            ? "font-mono text-code"
            : "rounded bg-surface-well px-1 py-0.5 font-mono text-code text-primary"
        }
      >
        {children}
      </code>
    ),
    table: ({ children }) => (
      <div className="my-2 overflow-x-auto">
        <table className="w-full border-collapse text-meta">{children}</table>
      </div>
    ),
    th: ({ children }) => (
      <th className="border-b border-rule-strong px-2 py-1 text-left font-semibold text-secondary">
        {children}
      </th>
    ),
    td: ({ children }) => (
      <td className="border-b border-rule px-2 py-1 text-secondary">{children}</td>
    ),
    hr: () => <hr className="my-4 border-rule" />,
    strong: ({ children }) => (
      <strong className="font-semibold text-primary">{children}</strong>
    ),
  };
  if (linkPolicy === "strict") {
    components.img = ({ src, alt }) => {
      const safe = safeMarkdownImageSrc(src);
      if (!safe) return <span>{alt ?? ""}</span>;
      return (
        <img
          src={safe}
          alt={alt ?? ""}
          loading="lazy"
          referrerPolicy="no-referrer"
          className="my-2 block max-w-full rounded-well"
        />
      );
    };
  }
  return components;
}

// D-30 / #258 AC4: memo keeps a long conversation from re-rendering every
// answer on each SSE tick; the default shallow compare is exactly right — a
// streaming answer changes `children` (string) and still re-renders, while a
// new `headingIds` Map also re-renders.
export const Markdown = memo(function Markdown({
  children,
  headingIds,
  linkPolicy = "default",
}: {
  children: string;
  headingIds?: Map<number, string>;
  linkPolicy?: MarkdownLinkPolicy;
}) {
  return (
    <div className={cx(LONG_TEXT, "text-body text-primary [&>*:first-child]:mt-0 [&>*:last-child]:mb-0")}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        urlTransform={
          linkPolicy === "strict"
            ? (url) => safeMarkdownHref(url) ?? ""
            : undefined
        }
        components={buildComponents(headingIds, linkPolicy)}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
});
