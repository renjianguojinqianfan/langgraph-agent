import { languageForPath } from "./codePreview";

export interface PreviewFailureCopy {
  title: string;
  hint: string;
}

/** Pre-request preview branch chosen from the path extension (#396). */
export type PreviewKind = "markdown" | "image" | "unsupported-image" | "text";

/** Client-side cap for image previews; the download endpoint streams any size. */
export const MAX_IMAGE_PREVIEW_BYTES = 10 * 1024 * 1024;

/** Image extensions a browser can render through `<img>`; matches the
 * image/* media types the backend serves on `/files/download`. */
const IMAGE_MIMES = new Map<string, string>([
  ["png", "image/png"],
  ["jpg", "image/jpeg"],
  ["jpeg", "image/jpeg"],
  ["gif", "image/gif"],
  ["webp", "image/webp"],
  ["svg", "image/svg+xml"],
  ["bmp", "image/bmp"],
  ["ico", "image/x-icon"],
  ["avif", "image/avif"],
]);

/** Common image formats browsers do not reliably decode: name them instead of
 * falling through to the generic binary refusal. */
const UNSUPPORTED_IMAGE_EXTENSIONS = new Set([
  "tif",
  "tiff",
  "heic",
  "heif",
  "psd",
]);

function extensionForPath(path: string): string {
  const name = path.split(/[\\/]+/).pop() ?? path;
  const dot = name.lastIndexOf(".");
  if (dot <= 0 || dot === name.length - 1) return "";
  return name.slice(dot + 1).toLowerCase();
}

export function imageMimeForPath(path: string): string | null {
  return IMAGE_MIMES.get(extensionForPath(path)) ?? null;
}

/**
 * Pick the preview face before issuing a request. Markdown gets the rendered
 * view, common images use the download endpoint (the text preview refuses
 * binaries with 415), other binary image extensions get a readable fallback,
 * and everything else keeps the existing text/code preview.
 */
export function previewKindForPath(path: string): PreviewKind {
  if (languageForPath(path) === "markdown") return "markdown";
  const ext = extensionForPath(path);
  if (IMAGE_MIMES.has(ext)) return "image";
  if (UNSUPPORTED_IMAGE_EXTENSIONS.has(ext)) return "unsupported-image";
  return "text";
}

export function imagePreviewTooLarge(bytes: number): boolean {
  return bytes > MAX_IMAGE_PREVIEW_BYTES;
}

export function unsupportedImageCopy(): PreviewFailureCopy {
  return {
    title: "该图片格式暂不支持预览",
    hint: "支持 PNG / JPEG / GIF / WebP / SVG / BMP / ICO / AVIF；请下载后用本地应用打开。",
  };
}

export function imageTooLargeCopy(): PreviewFailureCopy {
  return {
    title: "图片过大，未预览",
    hint: "图片超过 10MB 上限；请下载后查看。",
  };
}

export function imageDecodeFailureCopy(): PreviewFailureCopy {
  return {
    title: "图片无法显示",
    hint: "文件可能已损坏或不是有效图片；请下载后查看。",
  };
}

/**
 * Explicit link policy for Markdown rendered from workspace files. Only
 * http(s) and mailto URLs become anchors; relative paths, anchors, protocol-
 * relative URLs and all other schemes stay plain text. Images allow http(s)
 * only. Validation rejects whitespace/control characters and parses the URL.
 */
const LINK_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);
const IMAGE_PROTOCOLS = new Set(["http:", "https:"]);
const UNSAFE_URL_CHARS = /[\u0000-\u0020\u007f]|\s/;

function safeExternalUrl(
  raw: string | null | undefined,
  protocols: ReadonlySet<string>
): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed || UNSAFE_URL_CHARS.test(trimmed)) return null;
  const scheme = /^([a-zA-Z][a-zA-Z0-9+.-]*):/.exec(trimmed)?.[1];
  if (!scheme) return null;
  const protocol = `${scheme.toLowerCase()}:`;
  if (!protocols.has(protocol)) return null;
  try {
    if (!protocols.has(new URL(trimmed).protocol)) return null;
  } catch {
    return null;
  }
  return trimmed;
}

export function safeMarkdownHref(raw: string | null | undefined): string | null {
  return safeExternalUrl(raw, LINK_PROTOCOLS);
}

export function safeMarkdownImageSrc(raw: string | null | undefined): string | null {
  return safeExternalUrl(raw, IMAGE_PROTOCOLS);
}

/** FastAPI `detail` on a 404 that means the task record, not the file, is gone
 * (`backend/api/routes.py`: "task not found" / "file not found"). The preview
 * endpoint has no other 404 sources, so this one token splits the two copies. */
const TASK_NOT_FOUND_DETAIL = "task not found";

/**
 * Say why a preview failed and what to do next. The server already separates
 * these causes by status; flattening them into one line was the #266 bug.
 */
export function previewFailure(status: number, detail?: string): PreviewFailureCopy {
  switch (status) {
    case 0:
      return { title: "无法连接后台", hint: "确认服务在运行后重试。" };
    case 400:
      return {
        title: "路径超出任务工作区",
        hint: "预览被拒绝；请核对上方路径，再从文件列表重新选择。",
      };
    case 401:
      return {
        title: "登录已失效",
        hint: "重新登录后再试；预览和下载都需要有效登录。",
      };
    case 404:
      return detail?.includes(TASK_NOT_FOUND_DETAIL)
        ? { title: "任务不存在", hint: "任务记录已被删除；返回任务列表。" }
        : {
            title: "文件不存在",
            hint: "可能已被删除或移动；刷新文件列表后再试。",
          };
    case 409:
      return {
        title: "任务工作区不存在",
        hint: "检查任务目录是否还在；切回存在的目录或新建任务后再试。",
      };
    case 415:
      return {
        title: "二进制文件无法预览",
        hint: "直接下载后用本地应用打开。",
      };
    case 200:
      return {
        title: "预览响应异常",
        hint: "后台返回了无法解析的内容；请重试或直接下载。",
      };
    default:
      return {
        title: `预览失败（HTTP ${status}）`,
        hint: detail?.trim() || "稍后重试，或直接下载。",
      };
  }
}
