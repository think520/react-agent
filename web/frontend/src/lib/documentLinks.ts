/**
 * 资料跳转的统一落点。
 *
 * 以前三处（来源 chip、右侧来源栏、"引用"列表）各自拼 `/library?collection=…&document=…`
 * ——那是**资料库列表页**，而它不渲染 sections，于是 LibraryPage 里处理 `chunk` 的
 * 那段代码永远拿不到 `[data-chunk-id]` 节点："查看来源"跳过去以后**定位不到引用段落**。
 *
 * 现在一律进阅读器，并带上片段 id；阅读器读到 `chunk` 会落到分段视图并高亮那一段。
 */

export interface DocumentLinkSource {
  document_id?: string | null;
  collection?: string | null;
  /** 原文片段 id：本地来源的 source_id 就是 chunk id（web 来源不走这里）。 */
  source_id?: string | null;
  chunk_id?: string | null;
}

const READONLY_BINARY_EXT_RE = /\.(pdf|docx?|pptx?|png|jpe?g|webp|gif|svg)$/i;
const EDITABLE_TEXT_EXT_RE = /\.(md|markdown|txt)$/i;
const EDITABLE_DOCUMENT_KINDS = new Set(["md", "txt", "markdown", "course_document", "obsidian_note"]);

export function isEditableDocument(doc: { kind?: string | null; source?: string | null; relative_path?: string | null; title?: string | null } | null | undefined): boolean {
  if (!doc) return false;
  const kind = (doc.kind || "").trim().toLowerCase();
  if (!EDITABLE_DOCUMENT_KINDS.has(kind)) return false;
  const pathCandidate = (doc.relative_path || doc.source || doc.title || "").trim();
  if (READONLY_BINARY_EXT_RE.test(pathCandidate)) return false;
  if (/\.[a-z0-9]+$/i.test(pathCandidate) && !EDITABLE_TEXT_EXT_RE.test(pathCandidate)) return false;
  return true;
}

export function documentKindLabel(kind?: string | null): string {
  const normalized = (kind || "").trim().toUpperCase();
  if (!normalized) return "本地资料";
  const labels: Record<string, string> = {
    COURSE_DOCUMENT: "课程资料",
    DOCUMENT: "本地资料",
    MARKDOWN: "Markdown 资料",
    PDF: "PDF 资料",
    PPTX: "演示课件",
    SLIDES: "演示课件",
    DOCX: "Word 文档",
    TEXT: "文本文档",
    TXT: "文本文档",
    NOTE: "学习笔记",
  };
  return labels[normalized] || kind || "本地资料";
}

export function readerLocation(source: DocumentLinkSource | null | undefined): string | null {
  const documentId = source?.document_id;
  if (!documentId) return null;
  const collection = source?.collection === "wiki" ? "wiki" : "material";
  const chunk = source?.chunk_id || source?.source_id || "";
  const params = new URLSearchParams({ collection });
  if (chunk) params.set("chunk", chunk);
  return "/library/read/" + encodeURIComponent(documentId) + "?" + params.toString();
}
