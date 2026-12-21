import {
  Fragment,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { fileDownloadUrl, previewFile } from "../../api/client";
import {
  highlightLines,
  type HighlightToken,
  type HighlightedLines,
} from "../../lib/codeHighlight";
import {
  breadcrumbForPath,
  emptyFileCopy,
  gutterDigits,
  languageForPath,
  lineNumbers,
  previewLines,
  previewNotices,
} from "../../lib/codePreview";
import { cx } from "../../lib/cx";
import { formatBytes } from "../../lib/format";
import { createInertLedger, type InertLedger } from "../../lib/inertLedger";
import { Markdown } from "../../lib/markdown";
import type { NavigatorMode } from "../../lib/navigatorLayout";
import {
  imageDecodeFailureCopy,
  imageMimeForPath,
  imagePreviewTooLarge,
  imageTooLargeCopy,
  previewFailure,
  previewKindForPath,
  unsupportedImageCopy,
  type PreviewFailureCopy,
} from "../../lib/preview";
import type { FilePreview } from "../../types";
import { Button, IconButton } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { FileDownloadLink } from "./FileDownloadLink";

type State =
  | { phase: "loading" }
  | { phase: "ready"; preview: FilePreview }
  | { phase: "failed"; copy: PreviewFailureCopy };

type ImageState =
  | { phase: "loading" }
  | { phase: "ready"; url: string; size: number }
  | { phase: "failed"; copy: PreviewFailureCopy };

type MarkdownView = "rendered" | "source";

type CappedImageRead =
  | { kind: "ok"; blob: Blob; size: number }
  | { kind: "too-large" }
  | { kind: "empty" };

/**
 * Read an image response with a hard client-side byte cap even when the server
 * or a proxy strips Content-Length: stream chunks and stop as soon as the
 * limit is crossed instead of buffering the whole body.
 */
async function readCappedImage(res: Response, mime: string): Promise<CappedImageRead> {
  const reader = res.body?.getReader();
  if (!reader) {
    const raw = await res.blob();
    if (imagePreviewTooLarge(raw.size)) return { kind: "too-large" };
    if (raw.size === 0) return { kind: "empty" };
    const blob = raw.type === mime ? raw : new Blob([raw], { type: mime });
    return { kind: "ok", blob, size: raw.size };
  }
  const chunks: BlobPart[] = [];
  let total = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value || value.byteLength === 0) continue;
      total += value.byteLength;
      if (imagePreviewTooLarge(total)) {
        await reader.cancel().catch(() => {});
        return { kind: "too-large" };
      }
      // `slice()` gives a fresh Uint8Array<ArrayBuffer>, a valid BlobPart.
      chunks.push(value.slice());
    }
  } finally {
    reader.releaseLock();
  }
  if (total === 0) return { kind: "empty" };
  return { kind: "ok", blob: new Blob(chunks, { type: mime }), size: total };
}

export interface FilePreviewNavigator {
  open: boolean;
  mode: NavigatorMode;
  /** Panel width in px; the host owns it so borders stay inside the clamp. */
  width: number;
  onToggle: () => void;
  onClose: () => void;
  /** Builds the one navigator instance; the host lifts all tree state. */
  render: (focusToken: number) => ReactNode;
}

interface FilePreviewTabProps {
  taskId: string;
  path: string;
  /** Fetch on first activation, not on mount: hidden chips cost no request. */
  active: boolean;
  /** Narrow-screen drawer: a closed drawer must not fetch (#230). */
  visible: boolean;
  /** #346: present on the active preview tab when its navigator is available. */
  navigator?: FilePreviewNavigator;
}

function tokenStyle(token: HighlightToken): CSSProperties | undefined {
  if (!token.color && !token.fontStyle) return undefined;
  const style: CSSProperties = {};
  if (token.color) style.color = token.color;
  if (token.fontStyle) {
    if (token.fontStyle & 1) style.fontStyle = "italic";
    if (token.fontStyle & 2) style.fontWeight = 600;
    if (token.fontStyle & 4) style.textDecoration = "underline";
  }
  return style;
}

/** One rendered line. The gutter is a separate column, so line numbers never
 * share a text node with (or enter a copy selection from) the code. */
function CodeLine({ text, tokens }: { text: string; tokens?: HighlightToken[] }) {
  const parts = tokens ?? [{ content: text, offset: 0 }];
  return (
    <span className="block min-h-[1lh] whitespace-pre">
      {parts.map((token, index) => (
        <span key={index} style={tokenStyle(token)}>
          {token.content}
        </span>
      ))}
    </span>
  );
}

function Breadcrumb({ path }: { path: string }) {
  const { dirs, name } = breadcrumbForPath(path);
  return (
    <nav
      aria-label="文件路径"
      className="flex min-w-0 items-center gap-1 overflow-hidden whitespace-nowrap font-mono text-machine"
    >
      {dirs.map((dir, index) => (
        <Fragment key={`${dir}-${index}`}>
          <span
            className="min-w-0 shrink truncate text-tertiary"
            title={dir === "…" ? undefined : dir}
          >
            {dir}
          </span>
          <span aria-hidden="true" className="shrink-0 text-tertiary">
            /
          </span>
        </Fragment>
      ))}
      <span className="min-w-0 shrink truncate text-primary" title={name}>
        {name}
      </span>
    </nav>
  );
}

/**
 * One file-preview tab (#266, #344, #396): the third column switches to this
 * body instead of appending a preview below the file list. Read-only:
 * breadcrumb, size, download, line-number gutter and lazily highlighted code;
 * Markdown files default to a rendered view with a source toggle, and common
 * images render through the download endpoint with a readable fallback. The
 * download link is present in every state, including failures.
 */
export function FilePreviewTab({
  taskId,
  path,
  active,
  visible,
  navigator,
}: FilePreviewTabProps) {
  const [state, setState] = useState<State>({ phase: "loading" });
  const [load, setLoad] = useState(active && visible);
  const [highlighted, setHighlighted] = useState<HighlightedLines | null>(null);
  const [imageState, setImageState] = useState<ImageState>({ phase: "loading" });
  const [markdownView, setMarkdownView] = useState<MarkdownView>("rendered");
  const kind = previewKindForPath(path);
  const isImage = kind === "image";
  const isTextLike = kind !== "image" && kind !== "unsupported-image";

  // DashTabs keeps every open file tab mounted while hidden. Reset the
  // Markdown view on a file/task change and when this tab becomes inactive,
  // so switching to another file and back lands on the default rendered view;
  // staying on the same file (polling, re-renders) keeps the current choice.
  useEffect(() => {
    setMarkdownView("rendered");
  }, [taskId, path]);
  useEffect(() => {
    if (!active) setMarkdownView("rendered");
  }, [active]);

  // #346 navigator focus: opening moves focus into the tree (a token the tree
  // consumes once); Escape closes and returns focus to the toggle.
  const [focusToken, setFocusToken] = useState(0);
  const navigatorOpen = navigator?.open ?? false;
  const wasOpen = useRef(navigatorOpen);
  const wasActive = useRef(active);
  useEffect(() => {
    const becameActive = active && !wasActive.current;
    // Activating a tab must not steal focus from its chip, even when the task's
    // navigator was already open.
    if (navigatorOpen && !wasOpen.current && !becameActive) {
      setFocusToken((token) => token + 1);
    }
    wasOpen.current = navigatorOpen;
    wasActive.current = active;
  }, [navigatorOpen, active]);

  const toggleRef = useRef<HTMLButtonElement>(null);
  const navigatorId = useId();
  const onNavigatorKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Escape" || !navigator) return;
    event.preventDefault();
    navigator.onClose();
    toggleRef.current?.focus();
  };

  // While the tree floats over or fills the preview body, the covered body is
  // removed from the keyboard/AT order (D-27 ledger pattern). In side mode the
  // body is beside the tree, not covered, so it stays reachable.
  const bodyRef = useRef<HTMLDivElement>(null);
  const ledgerRef = useRef<InertLedger | null>(null);
  if (ledgerRef.current === null) ledgerRef.current = createInertLedger();
  const covered = navigatorOpen && navigator?.mode !== "side";
  useEffect(() => {
    ledgerRef.current?.apply(bodyRef.current, covered);
    return () => ledgerRef.current?.restoreAll();
  }, [covered]);

  useEffect(() => {
    if (active && visible) setLoad(true);
  }, [active, visible]);

  useEffect(() => {
    if (!load) return;
    if (!isTextLike) return;
    let cancelled = false;
    setState({ phase: "loading" });
    previewFile(taskId, path)
      .then((result) => {
        if (cancelled) return;
        if (result.data) setState({ phase: "ready", preview: result.data });
        else setState({ phase: "failed", copy: previewFailure(result.status, result.detail) });
      })
      .catch(() => {
        if (!cancelled) setState({ phase: "failed", copy: previewFailure(0) });
      });
    return () => {
      cancelled = true;
    };
  }, [taskId, path, load, isTextLike]);

  // Images are binary (the text preview answers 415 by design), so they use
  // the existing authenticated download endpoint. The blob stays local; the
  // object URL is revoked on path change/unmount and the response is capped.
  useEffect(() => {
    if (!load || !isImage) return;
    const mime = imageMimeForPath(path);
    if (!mime) return;
    let cancelled = false;
    const controller = new AbortController();
    let objectUrl: string | null = null;
    setImageState({ phase: "loading" });
    const fail = (copy: PreviewFailureCopy) => {
      if (!cancelled) setImageState({ phase: "failed", copy });
    };
    fetch(fileDownloadUrl(taskId, path), { signal: controller.signal })
      .then(async (res) => {
        if (cancelled) return;
        if (!res.ok) {
          const detail = await res
            .json()
            .then((body: unknown) => {
              const value = (body as { detail?: unknown } | null)?.detail;
              return typeof value === "string" ? value : "";
            })
            .catch(() => "");
          fail(previewFailure(res.status, detail));
          return;
        }
        const declared = res.headers.get("Content-Length");
        if (declared !== null) {
          const bytes = Number(declared);
          if (Number.isFinite(bytes) && imagePreviewTooLarge(bytes)) {
            const body = res.body;
            if (body) void body.cancel().catch(() => {});
            fail(imageTooLargeCopy());
            return;
          }
        }
        const result = await readCappedImage(res, mime);
        if (cancelled) return;
        if (result.kind === "too-large") {
          fail(imageTooLargeCopy());
          return;
        }
        if (result.kind === "empty") {
          fail(imageDecodeFailureCopy());
          return;
        }
        objectUrl = URL.createObjectURL(result.blob);
        setImageState({ phase: "ready", url: objectUrl, size: result.size });
      })
      .catch(() => {
        if (!cancelled) fail(previewFailure(0));
      });
    return () => {
      cancelled = true;
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [taskId, path, load, isImage]);

  const content =
    isTextLike && state.phase === "ready" ? state.preview.content : null;
  const model = useMemo(() => (content === null ? null : previewLines(content)), [content]);
  const language = languageForPath(path);

  // Highlight only what is shown, after the plain text is already on screen.
  // A failed grammar/chunk must leave the readable fallback untouched. The
  // rendered Markdown view does not pay for the grammar chunk until the user
  // switches to source.
  useEffect(() => {
    if (model === null || model.lines.length === 0 || (kind === "markdown" && markdownView === "rendered")) {
      setHighlighted(null);
      return;
    }
    let cancelled = false;
    setHighlighted(null);
    highlightLines(language, model.lines).then((tokens) => {
      if (!cancelled) setHighlighted(tokens);
    });
    return () => {
      cancelled = true;
    };
  }, [language, model, kind, markdownView]);

  const numbers = model ? lineNumbers(model.lines.length) : [];
  const notices =
    isTextLike && model
      ? previewNotices(state.phase === "ready" && state.preview.truncated, model.hiddenLines)
      : [];
  const textReady = isTextLike && state.phase === "ready" && model !== null;
  const empty = textReady && model && model.lines.length === 0 ? emptyFileCopy() : null;
  const rendered = model && highlighted?.length === model.lines.length ? highlighted : null;
  const unsupportedImage = kind === "unsupported-image" ? unsupportedImageCopy() : null;
  const loading = isImage ? imageState.phase === "loading" : isTextLike && state.phase === "loading";
  const failureCopy = isImage
    ? imageState.phase === "failed"
      ? imageState.copy
      : null
    : isTextLike && state.phase === "failed"
      ? state.copy
      : null;
  const displaySize =
    isImage && imageState.phase === "ready"
      ? imageState.size
      : isTextLike && state.phase === "ready"
        ? state.preview.size
        : null;
  const imageUrl = isImage && imageState.phase === "ready" ? imageState.url : null;
  const showMarkdownToggle =
    kind === "markdown" && textReady && model !== null && model.lines.length > 0;
  const showRenderedMarkdown = showMarkdownToggle && markdownView === "rendered";
  const showSource =
    textReady &&
    model !== null &&
    model.lines.length > 0 &&
    (kind !== "markdown" || markdownView === "source");

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-col gap-2 py-3">
      <div className="flex min-w-0 shrink-0 items-center gap-2 px-3">
        {navigator && (
          <IconButton
            ref={toggleRef}
            size="sm"
            icon="panel"
            aria-label={navigator.open ? "隐藏文件树" : "显示文件树"}
            aria-expanded={navigator.open}
            aria-controls={navigator.open ? navigatorId : undefined}
            title={navigator.open ? "隐藏文件树" : "显示文件树"}
            onClick={navigator.onToggle}
            className="shrink-0 text-tertiary"
          />
        )}
        <Icon name="file" size={14} className="text-tertiary" />
        <div className="min-w-0 flex-1" title={path}>
          <Breadcrumb path={path} />
        </div>
        {displaySize !== null && (
          <span className="shrink-0 font-mono text-machine tabular-nums text-tertiary">
            {formatBytes(displaySize)}
          </span>
        )}
        <FileDownloadLink taskId={taskId} path={path} />
      </div>

      <div className="relative flex min-h-0 flex-1">
        {navigatorOpen && navigator?.mode === "side" && (
          <aside
            id={navigatorId}
            onKeyDown={onNavigatorKeyDown}
            style={{ width: navigator.width }}
            className="box-border flex h-full min-h-0 shrink-0 border-r border-rule-strong bg-surface-sheet"
          >
            {navigator.render(focusToken)}
          </aside>
        )}

        <div
          ref={bodyRef}
          className="flex min-h-0 min-w-0 flex-1 flex-col gap-2 px-3"
        >
          {notices.length > 0 && (
            <div role="status" className="shrink-0">
              {notices.map((notice) => (
                <p key={notice} className="text-meta text-state-warn">
                  {notice}
                </p>
              ))}
            </div>
          )}

          {showMarkdownToggle && (
            <div
              role="group"
              aria-label="Markdown 视图"
              className="flex shrink-0 items-center gap-1.5"
            >
              <Button
                size="sm"
                variant={markdownView === "rendered" ? "outline" : "quiet"}
                aria-pressed={markdownView === "rendered"}
                onClick={() => setMarkdownView("rendered")}
              >
                预览
              </Button>
              <Button
                size="sm"
                variant={markdownView === "source" ? "outline" : "quiet"}
                aria-pressed={markdownView === "source"}
                onClick={() => setMarkdownView("source")}
              >
                源码
              </Button>
            </div>
          )}

          {loading && (
            <p role="status" className="text-body text-tertiary">
              加载中…
            </p>
          )}

          {failureCopy && (
            <div role="alert" className="rounded-well border border-rule bg-surface-well px-3 py-3">
              <p className="text-body text-primary">{failureCopy.title}</p>
              <p className="mt-1 text-meta text-tertiary">{failureCopy.hint}</p>
              <FileDownloadLink taskId={taskId} path={path} labeled />
            </div>
          )}

          {unsupportedImage && (
            <div role="status" className="rounded-well border border-rule bg-surface-well px-3 py-3">
              <p className="text-body text-primary">{unsupportedImage.title}</p>
              <p className="mt-1 text-meta text-tertiary">{unsupportedImage.hint}</p>
              <FileDownloadLink taskId={taskId} path={path} labeled />
            </div>
          )}

          {textReady && model && empty && (
            <div className="min-h-0 flex-1 rounded-well border border-rule bg-surface-well px-3 py-6">
              <p className="text-body text-secondary">{empty.title}</p>
              <p className="mt-1 text-meta text-tertiary">{empty.hint}</p>
            </div>
          )}

          {showRenderedMarkdown && model && (
            <div
              role="region"
              aria-label={`${path} 文件内容`}
              tabIndex={0}
              className="min-h-0 flex-1 overflow-auto rounded-well border border-rule bg-surface-well px-3 py-3"
            >
              <Markdown linkPolicy="strict">{model.lines.join("\n")}</Markdown>
            </div>
          )}

          {imageUrl !== null && (
            <div
              role="region"
              aria-label={`${path} 文件内容`}
              tabIndex={0}
              className="min-h-0 flex-1 overflow-auto rounded-well border border-rule bg-surface-well p-3"
            >
              <img
                src={imageUrl}
                alt={breadcrumbForPath(path).name}
                title={path}
                onError={() => {
                  URL.revokeObjectURL(imageUrl);
                  setImageState({ phase: "failed", copy: imageDecodeFailureCopy() });
                }}
                className="mx-auto block h-auto max-w-full rounded-control"
              />
            </div>
          )}

          {showSource && model && (
            <div
              role="region"
              aria-label={`${path} 文件内容`}
              tabIndex={0}
              className="min-h-0 flex-1 overflow-auto rounded-well border border-rule bg-surface-well"
            >
              <div className="flex w-max min-w-full">
                <div
                  aria-hidden="true"
                  className="sticky left-0 z-10 shrink-0 select-none border-r border-rule bg-surface-well px-2 py-2 text-right font-mono text-code tabular-nums text-tertiary"
                  style={{ minWidth: `${gutterDigits(numbers.length) + 2}ch` }}
                >
                  {numbers.map((number) => (
                    <div key={number} className="min-h-[1lh]">
                      {number}
                    </div>
                  ))}
                </div>
                <pre className="w-max shrink-0 px-3 py-2 font-mono text-code text-secondary [tab-size:2]">
                  {model.lines.map((line, index) => (
                    <CodeLine key={index} text={line} tokens={rendered?.[index]} />
                  ))}
                </pre>
              </div>
            </div>
          )}
        </div>

        {navigatorOpen && navigator && navigator.mode !== "side" && (
          <div
            id={navigatorId}
            onKeyDown={onNavigatorKeyDown}
            style={navigator.mode === "float" ? { width: navigator.width } : undefined}
            className={cx(
              "absolute z-20 box-border flex overflow-hidden",
              navigator.mode === "fill"
                ? "inset-0 bg-surface-column"
                : "inset-y-0 left-0 rounded-sheet border border-rule-strong bg-surface-sheet"
            )}
          >
            {navigator.render(focusToken)}
          </div>
        )}
      </div>
    </div>
  );
}
