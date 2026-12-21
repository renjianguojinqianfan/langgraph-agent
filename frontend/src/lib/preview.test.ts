import { describe, expect, it } from "vitest";
import {
  MAX_IMAGE_PREVIEW_BYTES,
  imageDecodeFailureCopy,
  imageMimeForPath,
  imagePreviewTooLarge,
  imageTooLargeCopy,
  previewFailure,
  previewKindForPath,
  safeMarkdownHref,
  safeMarkdownImageSrc,
  unsupportedImageCopy,
} from "./preview";

describe("previewFailure", () => {
  it("names the binary refusal and points at download", () => {
    const copy = previewFailure(415);
    expect(copy.title).toContain("二进制");
    expect(copy.hint).toContain("下载");
  });

  it("separates an escaped path from a missing file", () => {
    const escape = previewFailure(400);
    const missing = previewFailure(404);
    expect(escape.title).not.toBe(missing.title);
    expect(escape.title).toContain("工作区");
    expect(missing.title).toContain("不存在");
  });

  it("names a gone workspace with a next step", () => {
    const copy = previewFailure(409);
    expect(copy.title).toContain("工作区");
    expect(copy.hint).toContain("切回存在的目录");
  });

  it("separates a deleted task from a deleted file", () => {
    expect(previewFailure(404, "task not found").title).toBe("任务不存在");
    expect(previewFailure(404, "file not found").title).toBe("文件不存在");
  });

  it("treats a malformed 200 as a parse failure, not a success", () => {
    expect(previewFailure(200).title).toContain("异常");
  });

  it("distinguishes a network failure from an HTTP one", () => {
    expect(previewFailure(0).title).toBe("无法连接后台");
    expect(previewFailure(500, "boom").title).toBe("预览失败（HTTP 500）");
  });

  it("points an escaped-path failure at the path shown in the tab header", () => {
    expect(previewFailure(400).hint).toContain("核对上方路径");
  });

  it("says a stale login also blocks the download link", () => {
    expect(previewFailure(401).hint).toContain("下载");
  });

  it("keeps the server detail for unclassified failures", () => {
    expect(previewFailure(500, "boom").hint).toBe("boom");
    expect(previewFailure(500, "").hint).toContain("重试");
  });
});

describe("previewKindForPath", () => {
  it("routes markdown files to the rendered/source preview", () => {
    expect(previewKindForPath("README.md")).toBe("markdown");
    expect(previewKindForPath("docs/guide.markdown")).toBe("markdown");
    expect(previewKindForPath("docs/GUIDE.MD")).toBe("markdown");
  });

  it("routes every supported image format to the image preview", () => {
    for (const path of [
      "shot.png",
      "shot.jpg",
      "shot.jpeg",
      "anim.gif",
      "pic.webp",
      "logo.svg",
      "icon.bmp",
      "favicon.ico",
      "photo.avif",
      "assets/SHOT.PNG",
      "C:\\repo\\assets\\shot.jpeg",
    ]) {
      expect(previewKindForPath(path)).toBe("image");
    }
  });

  it("names binary image formats the browser cannot render", () => {
    expect(previewKindForPath("scan.tif")).toBe("unsupported-image");
    expect(previewKindForPath("scan.tiff")).toBe("unsupported-image");
    expect(previewKindForPath("photo.heic")).toBe("unsupported-image");
    expect(previewKindForPath("photo.heif")).toBe("unsupported-image");
    expect(previewKindForPath("design.psd")).toBe("unsupported-image");
  });

  it("keeps code, plain text and dotfiles on the existing text preview", () => {
    expect(previewKindForPath("src/app.ts")).toBe("text");
    expect(previewKindForPath("notes.txt")).toBe("text");
    expect(previewKindForPath(".env")).toBe("text");
    expect(previewKindForPath("LICENSE")).toBe("text");
    expect(previewKindForPath("trailing.")).toBe("text");
    expect(previewKindForPath("archive.tar.gz")).toBe("text");
  });
});

describe("imageMimeForPath", () => {
  it("maps supported extensions to the mime type used for the object URL", () => {
    expect(imageMimeForPath("a.png")).toBe("image/png");
    expect(imageMimeForPath("a.jpg")).toBe("image/jpeg");
    expect(imageMimeForPath("a.jpeg")).toBe("image/jpeg");
    expect(imageMimeForPath("a.gif")).toBe("image/gif");
    expect(imageMimeForPath("a.webp")).toBe("image/webp");
    expect(imageMimeForPath("a.svg")).toBe("image/svg+xml");
    expect(imageMimeForPath("a.bmp")).toBe("image/bmp");
    expect(imageMimeForPath("a.ico")).toBe("image/x-icon");
    expect(imageMimeForPath("a.avif")).toBe("image/avif");
  });

  it("returns null for unknown, unsupported or extensionless paths", () => {
    expect(imageMimeForPath("a.txt")).toBeNull();
    expect(imageMimeForPath("a.tiff")).toBeNull();
    expect(imageMimeForPath("README")).toBeNull();
    expect(imageMimeForPath(".png")).toBeNull();
  });
});

describe("image size cap and fallback copy", () => {
  it("allows the cap itself and flags one byte over", () => {
    expect(MAX_IMAGE_PREVIEW_BYTES).toBe(10 * 1024 * 1024);
    expect(imagePreviewTooLarge(0)).toBe(false);
    expect(imagePreviewTooLarge(MAX_IMAGE_PREVIEW_BYTES)).toBe(false);
    expect(imagePreviewTooLarge(MAX_IMAGE_PREVIEW_BYTES + 1)).toBe(true);
  });

  it("points oversized images at the 10MB cap and download", () => {
    const copy = imageTooLargeCopy();
    expect(copy.title).toContain("过大");
    expect(copy.hint).toContain("10MB");
    expect(copy.hint).toContain("下载");
  });

  it("names unsupported image formats and keeps download actionable", () => {
    const copy = unsupportedImageCopy();
    expect(copy.title).toContain("不支持");
    expect(copy.hint).toContain("PNG");
    expect(copy.hint).toContain("下载");
  });

  it("explains a decode failure without pretending the file is valid", () => {
    const copy = imageDecodeFailureCopy();
    expect(copy.title).toContain("无法显示");
    expect(copy.hint).toContain("下载");
  });
});

describe("safeMarkdownHref", () => {
  it("allows http, https and mailto links", () => {
    expect(safeMarkdownHref("https://example.com/docs")).toBe("https://example.com/docs");
    expect(safeMarkdownHref("http://example.com")).toBe("http://example.com");
    expect(safeMarkdownHref("mailto:dev@example.com")).toBe("mailto:dev@example.com");
    expect(safeMarkdownHref("HTTPS://example.com")).toBe("HTTPS://example.com");
    expect(safeMarkdownHref("  https://example.com  ")).toBe("https://example.com");
  });

  it("rejects script, data, file and other unsafe schemes", () => {
    expect(safeMarkdownHref("javascript:alert(1)")).toBeNull();
    expect(safeMarkdownHref("JaVaScRiPt:alert(1)")).toBeNull();
    expect(safeMarkdownHref("data:text/html;base64,PHNjcmlwdD4=")).toBeNull();
    expect(safeMarkdownHref("vbscript:msgbox(1)")).toBeNull();
    expect(safeMarkdownHref("file:///etc/passwd")).toBeNull();
    expect(safeMarkdownHref("ftp://example.com/a")).toBeNull();
  });

  it("rejects relative links, anchors and protocol-relative URLs", () => {
    expect(safeMarkdownHref("./other.md")).toBeNull();
    expect(safeMarkdownHref("docs/other.md")).toBeNull();
    expect(safeMarkdownHref("#section")).toBeNull();
    expect(safeMarkdownHref("//evil.example/a")).toBeNull();
    expect(safeMarkdownHref("/api/tasks")).toBeNull();
  });

  it("rejects empty, malformed and control-character URLs", () => {
    expect(safeMarkdownHref(null)).toBeNull();
    expect(safeMarkdownHref(undefined)).toBeNull();
    expect(safeMarkdownHref("")).toBeNull();
    expect(safeMarkdownHref("   ")).toBeNull();
    expect(safeMarkdownHref("https://example.com/a b")).toBeNull();
    expect(safeMarkdownHref("java\nscript:alert(1)")).toBeNull();
    expect(safeMarkdownHref("https://")).toBeNull();
  });
});

describe("safeMarkdownImageSrc", () => {
  it("allows only http and https image sources", () => {
    expect(safeMarkdownImageSrc("https://example.com/a.png")).toBe(
      "https://example.com/a.png"
    );
    expect(safeMarkdownImageSrc("http://example.com/a.svg")).toBe(
      "http://example.com/a.svg"
    );
    expect(safeMarkdownImageSrc("mailto:dev@example.com")).toBeNull();
    expect(safeMarkdownImageSrc("data:image/png;base64,AAAA")).toBeNull();
    expect(safeMarkdownImageSrc("javascript:alert(1)")).toBeNull();
    expect(safeMarkdownImageSrc("./local.png")).toBeNull();
    expect(safeMarkdownImageSrc("//evil.example/a.png")).toBeNull();
    expect(safeMarkdownImageSrc(null)).toBeNull();
  });
});
