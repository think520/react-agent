import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle, ArrowDown, ArrowUp, BookOpen, Check, ClipboardList, Columns2, Download, Eye,
  FileUp, Image as ImageIcon, Maximize2, Minimize2, Pencil, Pin, Plus,
  RotateCcw, ScanText, Sparkles, Trash2, X,
} from "lucide-react";
import { useLocation, useNavigate, useOutletContext } from "react-router-dom";

import { api } from "../lib/api";
import { readerLocation } from "../lib/documentLinks";
import { userMessageFor } from "../lib/errorHints";
import { MathText } from "../components/MathText";

const MemoNoteMathText = memo(MathText);
import {
  NoteMarkdownPreview,
  countUnclearMarks,
  findNextUnclearRange,
} from "../components/notes/NoteMarkdownPreview";
import type { AppOutletContext } from "../components/AppShell";
import { IconButton, EmptyState, LoadingState } from "../components/common";
import { MemoryManagerDialog } from "../components/MemoryManagerDialog";
import { useHandoffStore } from "../stores/handoffStore";
import { SearchField } from "../ui";
import { useConfirm } from "../ui/Modal";
import type {
  NoteAsset,
  NoteImportCapabilities,
  PersonalKnowledgeItem,
} from "../types";

interface NoteDraft {
  id: string;
  revision: number;
  scope: "global" | "library";
  markdown: string;
  pinned: boolean;
  references: Array<{ document_id: string; chunk_id?: string; title: string; page?: number }>;
  assets: NoteAsset[];
}

interface PendingMarkdownImport {
  filename: string;
  title: string;
  content: string;
  markdown: string;
  truncated: boolean;
}

interface PendingUploadItem {
  id: string;
  file: File;
  previewUrl: string | null;
  isPdf: boolean;
  width: number | null;
  height: number | null;
  lowRes: boolean;
}

interface TranscriptionMeta {
  engineUsed: "vision" | "deepseek_ocr";
  modelLabel: string;
  fallbackReason: string;
  isPdf: boolean;
  pdfFilename: string;
  warnings: string[];
}

type EditorMode = "edit" | "split" | "preview";
type ImportEngineChoice = "vision" | "deepseek_ocr";

const emptyDraft: NoteDraft = {
  id: "",
  revision: 0,
  scope: "library",
  markdown: "",
  pinned: false,
  references: [],
  assets: [],
};
const NOTE_DRAFT_PREFIX = "bobodan:note-draft:";
const NEW_NOTE_DRAFT_ID = "new";
const MAX_NOTE_CONTENT_LENGTH = 20000;
const MAX_NOTE_IMAGES = 6;
const LOW_RES_THRESHOLD = 800;
const TEXT_NOTE_EXTS = new Set(["md", "markdown", "txt"]);
const OCR_IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "webp"]);

function fileExt(name: string): string {
  const parts = name.toLocaleLowerCase().split(".");
  return parts.length > 1 ? parts[parts.length - 1] : "";
}

function stripExt(name: string): string {
  return name.replace(/\.[^.]+$/, "").trim() || "导入笔记";
}

function noteDraftKey(libraryId: string | undefined, draftId: string): string {
  return `${NOTE_DRAFT_PREFIX}${libraryId || "global"}:${draftId}`;
}

function readSavedDraft(key: string): NoteDraft | null {
  try {
    const value = localStorage.getItem(key);
    if (!value) return null;
    const parsed = JSON.parse(value) as Partial<NoteDraft>;
    return {
      ...emptyDraft,
      ...parsed,
      references: Array.isArray(parsed.references) ? parsed.references : [],
      assets: Array.isArray(parsed.assets) ? parsed.assets : [],
    };
  } catch {
    return null;
  }
}

function hasDraftContent(draft: NoteDraft): boolean {
  return Boolean(draft.markdown.trim() || draft.references.length || draft.assets.length || draft.pinned);
}

function toMarkdown(item: PersonalKnowledgeItem): string {
  return `# ${item.title}\n\n${item.content}`;
}

function parseMarkdown(markdown: string): { title: string; content: string } {
  const lines = markdown.split("\n");
  const first = (lines[0] || "").trim();
  if (first.startsWith("# ")) {
    const title = first.slice(2).trim();
    return { title: title || "无标题笔记", content: lines.slice(1).join("\n").trim() };
  }
  return { title: first.slice(0, 30) || "无标题笔记", content: markdown.trim() };
}

function normalizeImportedMarkdown(filename: string, rawText: string): PendingMarkdownImport {
  const trimmed = rawText.replace(/\r\n/g, "\n").trim();
  const baseTitle = stripExt(filename);
  const firstLine = (trimmed.split("\n")[0] || "").trim();
  const markdown = firstLine.startsWith("# ") ? trimmed : `# ${baseTitle}\n\n${trimmed}`;
  const parsed = parseMarkdown(markdown);
  const truncated = parsed.content.length > MAX_NOTE_CONTENT_LENGTH;
  return {
    filename,
    title: parsed.title || baseTitle,
    content: parsed.content.slice(0, MAX_NOTE_CONTENT_LENGTH),
    markdown,
    truncated,
  };
}

function triggerMarkdownDownload(filename: string, content: string) {
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename.endsWith(".md") ? filename : `${filename}.md`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function probeImageDimensions(url: string): Promise<{ width: number; height: number } | null> {
  return new Promise((resolve) => {
    if (typeof Image === "undefined") {
      resolve(null);
      return;
    }
    const img = new Image();
    const timer = window.setTimeout(() => resolve(null), 1500);
    img.onload = () => {
      window.clearTimeout(timer);
      resolve(img.naturalWidth > 0 && img.naturalHeight > 0
        ? { width: img.naturalWidth, height: img.naturalHeight }
        : null);
    };
    img.onerror = () => {
      window.clearTimeout(timer);
      resolve(null);
    };
    img.src = url;
  });
}

function computeLiveQuality(
  markdown: string,
  warnings: string[],
): { level: "high" | "review" | "low"; unclearCount: number; summary: string } {
  const unclearCount = countUnclearMarks(markdown);
  const compactLen = markdown.replace(/\[\s*模糊\s*\]|【\s*模糊\s*】/g, "").replace(/\s+/g, "").length;
  const severe = warnings.some((w) => /截断|空白|未识别|length|empty/i.test(w));

  if (compactLen < 15 || unclearCount >= 5 || severe) {
    return {
      level: "low",
      unclearCount,
      summary: compactLen < 15
        ? "有效文字偏少，建议检查光线与对焦后重拍或分半页重传。"
        : unclearCount >= 5
          ? `当前仍有 ${unclearCount} 处 [模糊]，建议对照原图逐处核对或分上下半页重拍。`
          : "识别过程存在告警，建议对照原图仔细复核内容。",
    };
  }
  if (unclearCount > 0 || warnings.length > 0) {
    return {
      level: "review",
      unclearCount,
      summary: unclearCount > 0
        ? `当前标出 ${unclearCount} 处 [模糊]，点击「跳到下一处」对照原图确认即可。`
        : "识别完成，存在轻微拍摄/解析提醒，建议快速浏览核对。",
    };
  }
  return {
    level: "high",
    unclearCount: 0,
    summary: "识别清晰且已无 [模糊] 标记，核对公式后即可直接保存。",
  };
}

/** P5G.5 + Wave B2 + Wave B+：个人笔记工作台 — 多图拼页防脑补转录、看图复核公式、原图留存与单篇 .md 导出。 */
export function NotesPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { documents, activeLibrary, settings } = useOutletContext<AppOutletContext>();
  const draftLibraryId = activeLibrary?.library_id;
  const storageKeyFor = useCallback(
    (item: { id: string } | null) => noteDraftKey(draftLibraryId, (item && item.id) || NEW_NOTE_DRAFT_ID),
    [draftLibraryId],
  );
  const [notes, setNotes] = useState<PersonalKnowledgeItem[]>([]);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState<NoteDraft | null>(
    () => readSavedDraft(noteDraftKey(draftLibraryId, NEW_NOTE_DRAFT_ID)),
  );
  const latestDraftRef = useRef<NoteDraft | null>(draft);
  const draftMarkdown = draft?.markdown || "";
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedPreviewMarkdown(draftMarkdown);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [draftMarkdown]);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [editorMode, setEditorMode] = useState<EditorMode>("edit");
  const [debouncedPreviewMarkdown, setDebouncedPreviewMarkdown] = useState(draft?.markdown || "");
  const [generatingNoteQuiz, setGeneratingNoteQuiz] = useState(false);
  const [viewingNote, setViewingNote] = useState<PersonalKnowledgeItem | null>(null);
  const [viewerAssetIndex, setViewerAssetIndex] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [managerOpen, setManagerOpen] = useState(false);
  const importInputRef = useRef<HTMLInputElement>(null);
  const appendImagesInputRef = useRef<HTMLInputElement>(null);

  // Batch Markdown import confirmation
  const [pendingMarkdownImports, setPendingMarkdownImports] = useState<PendingMarkdownImport[] | null>(null);

  // Explicit HITL confirmation for handwritten images (1..6) or scanned PDF
  const [pendingUploads, setPendingUploads] = useState<PendingUploadItem[]>([]);
  const [importCaps, setImportCaps] = useState<NoteImportCapabilities | null>(null);
  const [capsChecking, setCapsChecking] = useState(false);
  const [selectedEngine, setSelectedEngine] = useState<ImportEngineChoice>("vision");
  const [selectedVisionRef, setSelectedVisionRef] = useState("");
  const [transcribing, setTranscribing] = useState(false);
  const [importError, setImportError] = useState("");

  // Handwritten proofread state
  const [transcriptionMeta, setTranscriptionMeta] = useState<TranscriptionMeta | null>(null);
  const [activeDraftAssetIdx, setActiveDraftAssetIdx] = useState(0);
  const [assetZoomed, setAssetZoomed] = useState(false);
  const [polishing, setPolishing] = useState(false);
  const [prePolishMarkdown, setPrePolishMarkdown] = useState<string | null>(null);

  const { confirm, confirmElement } = useConfirm();

  const clearPendingUploads = useCallback(() => {
    setPendingUploads((current) => {
      for (const item of current) {
        if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
      }
      return [];
    });
    setImportError("");
  }, []);

  const clearProofreadState = useCallback(() => {
    setTranscriptionMeta(null);
    setActiveDraftAssetIdx(0);
    setAssetZoomed(false);
    setPrePolishMarkdown(null);
  }, []);

  useEffect(() => () => {
    setPendingUploads((current) => {
      for (const item of current) {
        if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
      }
      return [];
    });
  }, []);

  async function loadNotes() {
    setLoading(true);
    setError("");
    try {
      const result = await api.memoryKnowledge();
      setNotes(result.items);
      setViewingNote((current) => (current ? result.items.find((item) => item.id === current.id) || null : null));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法读取笔记。");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void loadNotes(); }, []);

  const persistDraft = useCallback((next: NoteDraft | null) => {
    if (!next) return;
    const key = noteDraftKey(draftLibraryId, next.id || NEW_NOTE_DRAFT_ID);
    try {
      if (hasDraftContent(next)) window.localStorage.setItem(key, JSON.stringify(next));
      else window.localStorage.removeItem(key);
    } catch {
      // ignore storage errors
    }
  }, [draftLibraryId]);

  useEffect(() => {
    const saved = readSavedDraft(noteDraftKey(draftLibraryId, NEW_NOTE_DRAFT_ID));
    latestDraftRef.current = saved;
    setDraft(saved);
  }, [draftLibraryId]);

  useEffect(() => {
    if (draft?.assets.length && !importCaps) {
      void api.noteImportCapabilities().then(setImportCaps).catch(() => {});
    }
  }, [draft?.assets.length, importCaps]);

  useEffect(() => {
    latestDraftRef.current = draft;
    if (!draft) return;
    const timer = window.setTimeout(() => persistDraft(draft), 250);
    return () => window.clearTimeout(timer);
  }, [draft, persistDraft]);

  useEffect(() => {
    const flush = () => persistDraft(latestDraftRef.current);
    const onVisibilityChange = () => {
      if (document.visibilityState === "hidden") flush();
    };
    window.addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.removeEventListener("pagehide", flush);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      flush();
    };
  }, [persistDraft]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return needle ? notes.filter((item) => `${item.title} ${item.content}`.toLocaleLowerCase().includes(needle)) : notes;
  }, [notes, query]);

  const draftTitle = useMemo(() => (draft ? parseMarkdown(draft.markdown).title : ""), [draft]);
  const draftContentLength = useMemo(() => (draft ? parseMarkdown(draft.markdown).content.length : 0), [draft]);
  const liveQuality = useMemo(
    () => (draft ? computeLiveQuality(draft.markdown, transcriptionMeta?.warnings || []) : null),
    [draft, transcriptionMeta],
  );

  const pendingIsPdf = pendingUploads.length === 1 && pendingUploads[0].isPdf;
  const hasLowResPending = pendingUploads.some((item) => item.lowRes);

  function startNew() {
    persistDraft(latestDraftRef.current);
    clearProofreadState();
    setViewingNote(null);
    setViewerAssetIndex(null);
    setPendingMarkdownImports(null);
    setDraft(readSavedDraft(noteDraftKey(draftLibraryId, NEW_NOTE_DRAFT_ID)) || { ...emptyDraft, scope: activeLibrary ? "library" : "global" });
    setEditorMode("edit");
    setError("");
    setNotice("");
  }

  function startEdit(item: PersonalKnowledgeItem) {
    persistDraft(latestDraftRef.current);
    clearProofreadState();
    setViewingNote(null);
    setViewerAssetIndex(null);
    setPendingMarkdownImports(null);
    const saved = readSavedDraft(storageKeyFor(item));
    if (saved && hasDraftContent(saved)) {
      setDraft(saved);
      setEditorMode(saved.assets.length ? "split" : "edit");
      setError("");
      setNotice("已恢复这篇笔记没保存的修改。");
      return;
    }
    setDraft({
      id: item.id,
      revision: item.revision,
      scope: item.scope,
      markdown: toMarkdown(item),
      pinned: item.pinned,
      references: item.references || [],
      assets: item.assets || [],
    });
    setEditorMode((item.assets || []).length > 0 ? "split" : "edit");
    setError("");
    setNotice("");
    if ((item.assets || []).length > 0 && !importCaps) {
      void api.noteImportCapabilities().then(setImportCaps).catch(() => {});
    }
  }

  function closeEditor() {
    persistDraft(draft);
    clearProofreadState();
    setNotice(draft && hasDraftContent(draft) ? "草稿已保留，点“写笔记”可以继续。" : "");
    setDraft(null);
    setEditorMode("edit");
    setError("");
  }

  function toggleReference(documentId: string, title: string) {
    if (!draft) return;
    const exists = draft.references.some((ref) => ref.document_id === documentId);
    setDraft({
      ...draft,
      references: exists
        ? draft.references.filter((ref) => ref.document_id !== documentId)
        : [...draft.references, { document_id: documentId, title }],
    });
  }

  function handleEditorKeyDown(event: React.KeyboardEvent) {
    if (event.key === "Escape") { event.preventDefault(); closeEditor(); }
    else if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); void saveNote(); }
    else if (event.key === "\\" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      setEditorMode((current) => (current === "split" ? "edit" : "split"));
    }
  }

  function openModelsSettings() {
    const next = new URLSearchParams(location.search);
    next.set("settings", "models");
    navigate({ pathname: location.pathname, search: `?${next.toString()}` });
  }

  function buildUploadItem(file: File): PendingUploadItem {
    const ext = fileExt(file.name);
    const isPdf = ext === "pdf" || file.type === "application/pdf";
    const previewUrl = !isPdf && typeof URL.createObjectURL === "function" ? URL.createObjectURL(file) : null;
    return {
      id: `${file.name}-${file.size}-${Math.random().toString(36).slice(2, 8)}`,
      file,
      previewUrl,
      isPdf,
      width: null,
      height: null,
      lowRes: false,
    };
  }

  function probeAndUpdateDimensions(items: PendingUploadItem[]) {
    for (const item of items) {
      if (!item.previewUrl || item.isPdf) continue;
      void probeImageDimensions(item.previewUrl).then((dims) => {
        if (!dims) return;
        const lowRes = dims.width < LOW_RES_THRESHOLD || dims.height < LOW_RES_THRESHOLD;
        setPendingUploads((current) => current.map((entry) => (
          entry.id === item.id ? { ...entry, width: dims.width, height: dims.height, lowRes } : entry
        )));
      });
    }
  }

  async function openHandwritingConfirmation(files: File[]) {
    clearPendingUploads();
    const isPdfBatch = files.some((f) => fileExt(f.name) === "pdf" || f.type === "application/pdf");
    const limited = isPdfBatch ? [files.find((f) => fileExt(f.name) === "pdf" || f.type === "application/pdf")!] : files.slice(0, MAX_NOTE_IMAGES);
    if (!isPdfBatch && files.length > MAX_NOTE_IMAGES) {
      setNotice(`单篇笔记最多合并 ${MAX_NOTE_IMAGES} 张手写照片，已载入前 ${MAX_NOTE_IMAGES} 张。`);
    } else if (isPdfBatch && files.length > 1) {
      setNotice("扫描 PDF 需单独识别，已先载入第一份 PDF。");
    }

    const queue = limited.map(buildUploadItem);
    setPendingUploads(queue);
    probeAndUpdateDimensions(queue);
    setImportError("");
    setCapsChecking(true);
    try {
      const caps = await api.noteImportCapabilities();
      setImportCaps(caps);
      const preferred: ImportEngineChoice = isPdfBatch
        ? "deepseek_ocr"
        : (caps.recommended_image_engine === "vision" ? "vision" : "deepseek_ocr");
      setSelectedEngine(preferred);
      setSelectedVisionRef(caps.vision_models[0]?.ref || "");
    } catch (reason) {
      setImportCaps(null);
      setImportError(userMessageFor(reason, "暂时无法检查视觉模型与 DeepSeek OCR 配置状态。"));
    } finally {
      setCapsChecking(false);
    }
  }

  function appendPendingImages(files: File[]) {
    if (!files.length || pendingIsPdf) return;
    const valid = files.filter((file) => OCR_IMAGE_EXTS.has(fileExt(file.name)) || file.type.startsWith("image/"));
    if (!valid.length) return;
    const remaining = Math.max(0, MAX_NOTE_IMAGES - pendingUploads.length);
    if (remaining <= 0) {
      setImportError(`单篇笔记最多合并 ${MAX_NOTE_IMAGES} 张手写照片。`);
      return;
    }
    const additions = valid.slice(0, remaining).map(buildUploadItem);
    setPendingUploads((current) => [...current, ...additions]);
    probeAndUpdateDimensions(additions);
    if (valid.length > remaining) {
      setImportError(`已达到单篇 ${MAX_NOTE_IMAGES} 张上限，其余图片未加入。`);
    } else {
      setImportError("");
    }
  }

  function movePendingUpload(index: number, delta: -1 | 1) {
    const target = index + delta;
    if (target < 0 || target >= pendingUploads.length) return;
    setPendingUploads((current) => {
      const copy = [...current];
      const [moved] = copy.splice(index, 1);
      copy.splice(target, 0, moved);
      return copy;
    });
  }

  function removePendingUpload(id: string) {
    setPendingUploads((current) => {
      const found = current.find((entry) => entry.id === id);
      if (found?.previewUrl) URL.revokeObjectURL(found.previewUrl);
      return current.filter((entry) => entry.id !== id);
    });
  }

  async function handleImportFiles(fileList: File[]) {
    if (!fileList.length) return;
    setError("");
    setNotice("");
    const textFiles: File[] = [];
    const ocrFiles: File[] = [];
    const unsupported: string[] = [];

    for (const file of fileList) {
      const ext = fileExt(file.name);
      if (TEXT_NOTE_EXTS.has(ext) || file.type.startsWith("text/")) textFiles.push(file);
      else if (OCR_IMAGE_EXTS.has(ext) || file.type.startsWith("image/") || ext === "pdf" || file.type === "application/pdf") ocrFiles.push(file);
      else unsupported.push(file.name);
    }

    if (unsupported.length) {
      setError(`暂不支持作为笔记导入：${unsupported.join("、")}（支持 .md、.txt、手写照片或扫描 PDF）。`);
    }

    if (textFiles.length === 1 && ocrFiles.length === 0) {
      try {
        const raw = await textFiles[0].text();
        if (!raw.trim()) {
          setError(`「${textFiles[0].name}」为空文件，没有可导入的正文。`);
          return;
        }
        const prepared = normalizeImportedMarkdown(textFiles[0].name, raw);
        persistDraft(latestDraftRef.current);
        clearProofreadState();
        setViewingNote(null);
        setViewerAssetIndex(null);
        setPendingMarkdownImports(null);
        setDraft({
          ...emptyDraft,
          scope: activeLibrary ? "library" : "global",
          markdown: prepared.markdown,
        });
        setEditorMode("split");
        setNotice(
          prepared.truncated
            ? `已载入「${textFiles[0].name}」，正文超过 ${MAX_NOTE_CONTENT_LENGTH} 字，请精简后保存。`
            : `已载入「${textFiles[0].name}」，可在右侧实时预览公式与排版后保存。`,
        );
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : "读取本地文件失败。");
      }
      return;
    }

    if (textFiles.length > 1) {
      const parsed: PendingMarkdownImport[] = [];
      for (const file of textFiles) {
        try {
          const raw = await file.text();
          if (raw.trim()) parsed.push(normalizeImportedMarkdown(file.name, raw));
        } catch {
          // skip unreadable file
        }
      }
      if (parsed.length) {
        setPendingMarkdownImports(parsed);
        setViewingNote(null);
      } else {
        setError("选中的文本文件均为空，无法导入。");
      }
      if (ocrFiles.length > 0) {
        void openHandwritingConfirmation(ocrFiles);
      }
      return;
    }

    if (ocrFiles.length > 0) {
      void openHandwritingConfirmation(ocrFiles);
    }
  }

  async function confirmBatchMarkdownImport() {
    if (!pendingMarkdownImports?.length || working) return;
    setWorking(true);
    setError("");
    let created = 0;
    let truncatedCount = 0;
    try {
      for (const item of pendingMarkdownImports) {
        await api.createMemoryKnowledge({
          scope: activeLibrary ? "library" : "global",
          kind: "course_insight",
          title: item.title.slice(0, 120),
          content: item.content,
          pinned: false,
          references: [],
        });
        created += 1;
        if (item.truncated) truncatedCount += 1;
      }
      setPendingMarkdownImports(null);
      setNotice(
        truncatedCount > 0
          ? `已批量导入 ${created} 篇笔记（其中 ${truncatedCount} 篇超长已按 ${MAX_NOTE_CONTENT_LENGTH} 字截断）。`
          : `已批量导入 ${created} 篇 Markdown 笔记。`,
      );
      await loadNotes();
    } catch (reason) {
      setError(userMessageFor(reason, "批量导入笔记失败。"));
    } finally {
      setWorking(false);
    }
  }

  async function confirmHandwritingTranscribe() {
    if (!pendingUploads.length || transcribing) return;
    setTranscribing(true);
    setImportError("");
    const scope = activeLibrary ? "library" : "global";
    const files = pendingUploads.map((item) => item.file);
    const isPdf = pendingIsPdf;
    const pdfFilename = isPdf ? files[0].name : "";
    try {
      const result = await api.transcribeNoteFiles(files, {
        engine: isPdf ? "deepseek_ocr" : selectedEngine,
        provider: !isPdf && selectedEngine === "vision" ? (selectedVisionRef || undefined) : undefined,
        scope,
        confirmed: true,
      });
      persistDraft(latestDraftRef.current);
      clearProofreadState();
      setViewingNote(null);
      setViewerAssetIndex(null);
      setPendingMarkdownImports(null);
      setTranscriptionMeta({
        engineUsed: result.engine_used,
        modelLabel: result.model_label,
        fallbackReason: result.fallback_reason || "",
        isPdf,
        pdfFilename,
        warnings: result.quality?.warnings || [],
      });
      setDraft({
        ...emptyDraft,
        scope,
        markdown: result.markdown,
        assets: result.assets || [],
      });
      setEditorMode("split");
      clearPendingUploads();
      setNotice(
        result.fallback_reason
          ? result.fallback_reason
          : result.engine_used === "vision"
            ? `已通过视觉模型（${result.model_label}）完成防脑补转录，原图已关联留存，校对 [模糊] 处后即可保存。`
            : "DeepSeek OCR 已识别手写内容，可对照原图校对公式，或点击「AI 看图复核公式」二次校对。",
      );
    } catch (reason) {
      setImportError(userMessageFor(reason, "手写笔记识别失败，请稍后重试。"));
    } finally {
      setTranscribing(false);
    }
  }

  function jumpToNextUnclear() {
    if (!draft) return;
    if (editorMode === "preview") setEditorMode("split");
    window.requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      const from = el.selectionEnd ?? 0;
      const range = findNextUnclearRange(draft.markdown, from);
      if (!range) return;
      el.focus();
      el.setSelectionRange(range.start, range.end);
      const beforeLines = draft.markdown.slice(0, range.start).split("\n").length;
      const lineHeight = 24;
      el.scrollTop = Math.max(0, (beforeLines - 4) * lineHeight);
    });
  }

  function removeDraftAsset(asset: NoteAsset) {
    if (!draft) return;
    const nextAssets = draft.assets.filter((item) => item.asset_id !== asset.asset_id);
    setDraft({ ...draft, assets: nextAssets });
    setActiveDraftAssetIdx((idx) => Math.max(0, Math.min(idx, nextAssets.length - 1)));
    // Best-effort cleanup if this asset isn't saved on any existing note
    if (!draft.id) {
      void api.deleteNoteAsset(asset.asset_id, asset.scope).catch(() => {});
    }
  }

  async function polishDraftFormulas() {
    if (!draft || !draft.markdown.trim() || polishing) return;
    setPolishing(true);
    setError("");
    const snapshot = draft.markdown;
    try {
      const result = await api.polishNoteFormula(draft.markdown, {
        provider: selectedVisionRef || undefined,
        asset_ids: draft.assets.map((asset) => asset.asset_id),
        scope: draft.scope,
      });
      setPrePolishMarkdown(snapshot);
      setDraft((current) => (current ? { ...current, markdown: result.markdown } : current));
      setEditorMode("split");
      setNotice(
        result.mode_note
          || (result.used_vision
            ? "已结合原始手写照片完成看图校对与公式排版（可点击「撤回排版」还原）。"
            : "已完成公式与排版校对（仅修语法不改原意，可点击「撤回排版」还原）。"),
      );
    } catch (reason) {
      setError(userMessageFor(reason, "公式排版修正失败。"));
    } finally {
      setPolishing(false);
    }
  }

  function undoPolish() {
    if (prePolishMarkdown === null || !draft) return;
    setDraft({ ...draft, markdown: prePolishMarkdown });
    setPrePolishMarkdown(null);
    setNotice("已撤回刚才的公式排版修正。");
  }

  async function exportNoteMarkdown(item: PersonalKnowledgeItem) {
    setError("");
    try {
      const exported = await api.exportSingleNote(item.id);
      triggerMarkdownDownload(exported.filename || `${item.title}.md`, exported.content);
      setNotice(`已导出电子版笔记「${exported.filename}」。`);
    } catch (reason) {
      setError(userMessageFor(reason, "导出笔记失败。"));
    }
  }

  function practiceFromNote(title: string, content: string) {
    const excerpt = content.replace(/\s+/g, " ").trim().slice(0, 320);
    useHandoffStore.getState().setPracticeTopic(`基于我的学习笔记《${title}》出题：\n${excerpt}`);
    navigate("/practice");
  }

  async function saveNote() {
    if (!draft) return;
    const { title, content } = parseMarkdown(draft.markdown);
    if (!title.trim() || !content.trim()) { setError("先写下笔记正文，再保存。"); return; }
    if (content.length > MAX_NOTE_CONTENT_LENGTH) { setError("笔记正文最多 " + MAX_NOTE_CONTENT_LENGTH + " 字，请精简后再保存。"); return; }
    setWorking(true);
    setError("");
    setNotice("");
    try {
      let savedItem: PersonalKnowledgeItem | null = null;
      if (draft.id) {
        const res = await api.updateMemoryKnowledge(draft.id, draft.revision, {
          title: title.trim(),
          content: content.trim(),
          pinned: draft.pinned,
          references: draft.references,
          assets: draft.assets,
        });
        savedItem = res.item || null;
      } else {
        const res = await api.createMemoryKnowledge({
          scope: draft.scope,
          kind: "course_insight",
          title: title.trim(),
          content: content.trim(),
          pinned: draft.pinned,
          references: draft.references,
          assets: draft.assets,
        });
        savedItem = res.item || null;
      }
      window.localStorage.removeItem(storageKeyFor(draft));
      latestDraftRef.current = null;
      clearProofreadState();
      setDraft(null);
      setEditorMode("edit");
      if (savedItem?.id) {
        setViewingNote(savedItem);
        setViewerAssetIndex(null);
      }
      setNotice("笔记已保存。");
      await loadNotes();
    } catch (reason) {
      setError(userMessageFor(reason, "保存失败。"));
    } finally {
      setWorking(false);
    }
  }

  async function togglePin(item: PersonalKnowledgeItem) {
    try {
      await api.updateMemoryKnowledge(item.id, item.revision, { pinned: !item.pinned });
      await loadNotes();
    } catch (reason) {
      setError(userMessageFor(reason, "操作失败。"));
    }
  }

  async function removeNote(item: PersonalKnowledgeItem) {
    if (!(await confirm({ title: `删除笔记“${item.title}”？`, detail: "删除后正文与关联手写原图将无法恢复。", confirmLabel: "删除笔记", danger: true }))) return;
    try {
      await api.deleteMemoryKnowledge(item.id);
      window.localStorage.removeItem(storageKeyFor(item));
      if (viewingNote?.id === item.id) {
        setViewingNote(null);
        setViewerAssetIndex(null);
      }
      await loadNotes();
    } catch (reason) {
      setError(userMessageFor(reason, "删除失败。"));
    }
  }

  const canConfirmTranscribe = Boolean(
    importCaps && (
      pendingIsPdf
        ? importCaps.ocr.available
        : (selectedEngine === "vision" ? importCaps.vision_available : importCaps.ocr.available)
    ),
  );
  const canVisualPolish = Boolean(draft && draft.assets.length > 0 && importCaps?.vision_available);
  const activeDraftAsset = draft && draft.assets.length > 0
    ? draft.assets[Math.min(activeDraftAssetIdx, draft.assets.length - 1)]
    : null;

  return (
    <section className="page-scroll">
      {confirmElement}
      <div className="page-container notes-container">
        <input
          ref={importInputRef}
          type="file"
          multiple
          hidden
          accept=".md,.markdown,.txt,image/png,image/jpeg,image/webp,.pdf"
          aria-label="选择要导入的笔记文件"
          onChange={(event) => {
            const picked = Array.from(event.target.files || []);
            event.target.value = "";
            void handleImportFiles(picked);
          }}
        />
        <input
          ref={appendImagesInputRef}
          type="file"
          multiple
          hidden
          accept="image/png,image/jpeg,image/webp"
          aria-label="继续添加手写照片"
          onChange={(event) => {
            const picked = Array.from(event.target.files || []);
            event.target.value = "";
            appendPendingImages(picked);
          }}
        />
        <header className="notes-header">
          <div>
            <h2>我的笔记</h2>
          </div>
          <div className="notes-header-actions">
            <SearchField className="notes-search" value={query} onChange={setQuery} placeholder="搜索笔记" ariaLabel="搜索笔记" />
            <button className="quiet-button" type="button" onClick={() => importInputRef.current?.click()}>
              <FileUp size={16} />导入笔记
            </button>
            <button className="quiet-button" type="button" onClick={() => setManagerOpen(true)}>管理全部</button>
            <button className={draft ? "quiet-button" : "primary-button"} type="button" onClick={startNew}><Plus size={16} />写笔记</button>
          </div>
        </header>

        {error && <div className="settings-error">{error}</div>}
        {notice && <div className="settings-notice"><Check size={16} />{notice}</div>}

        {pendingUploads.length > 0 && (
          <section
            className="web-consent-card hitl-card pending"
            data-state={importCaps && !canConfirmTranscribe ? "rejected" : "pending"}
            role="region"
            aria-label="手写笔记识别确认"
          >
            <header>
              <span><ScanText size={15} />{pendingIsPdf ? "扫描 PDF 识字确认" : `手写笔记识别确认（${pendingUploads.length}/${MAX_NOTE_IMAGES} 张）`}</span>
              <strong className="hitl-status-pill">
                {capsChecking
                  ? "正在检查引擎"
                  : importCaps && !canConfirmTranscribe
                    ? "需先配置识别模型"
                    : "需明确确认后上传"}
              </strong>
            </header>

            {!pendingIsPdf && (
              <ul className="note-shooting-tips" aria-label="提高手写识别准确率的拍摄建议">
                <li><strong>垂直俯拍</strong>：光线均匀处正对纸面拍摄，避免倾斜变形和阴影反光。</li>
                <li><strong>分半页特写</strong>：整页字小密集时，建议分上半页、下半页拍两张特写，多张将按顺序拼成一篇笔记。</li>
                <li><strong>防脑补核对</strong>：视觉模型会自动用 <code>[模糊]</code> 标出看不清的字，不胡乱猜测，方便你逐处复核。</li>
              </ul>
            )}

            <div className="note-import-queue" aria-label="待识别文件顺序">
              {pendingUploads.map((item, idx) => (
                <div key={item.id} className="note-import-queue-item">
                  {item.previewUrl ? (
                    <img src={item.previewUrl} alt={`待识别照片 ${idx + 1}：${item.file.name}`} className="note-import-queue-thumb" />
                  ) : (
                    <span className="note-import-queue-thumb" aria-hidden="true"><ScanText size={18} /></span>
                  )}
                  <div className="note-import-queue-meta">
                    <strong>{pendingUploads.length > 1 ? `第 ${idx + 1} 张 · ${item.file.name}` : item.file.name}</strong>
                    <small>
                      {(item.file.size / 1024).toFixed(0)} KB
                      {item.width && item.height ? ` · ${item.width}×${item.height}px` : ""}
                    </small>
                    {item.lowRes && (
                      <span className="note-lowres-tag">
                        <AlertTriangle size={12} />分辨率偏低（不足 {LOW_RES_THRESHOLD}px），若字小建议分半页近拍
                      </span>
                    )}
                  </div>
                  {!pendingIsPdf && (
                    <div className="note-import-queue-actions">
                      <IconButton label="上移" disabled={idx === 0 || transcribing} onClick={() => movePendingUpload(idx, -1)}>
                        <ArrowUp size={14} />
                      </IconButton>
                      <IconButton label="下移" disabled={idx === pendingUploads.length - 1 || transcribing} onClick={() => movePendingUpload(idx, 1)}>
                        <ArrowDown size={14} />
                      </IconButton>
                      <IconButton label="移除" disabled={transcribing} onClick={() => removePendingUpload(item.id)}>
                        <X size={14} />
                      </IconButton>
                    </div>
                  )}
                </div>
              ))}
              {!pendingIsPdf && pendingUploads.length < MAX_NOTE_IMAGES && (
                <button
                  type="button"
                  className="quiet-button"
                  disabled={transcribing}
                  onClick={() => appendImagesInputRef.current?.click()}
                >
                  <Plus size={14} />继续加图（如补拍下半页，还可加 {MAX_NOTE_IMAGES - pendingUploads.length} 张）
                </button>
              )}
            </div>

            {capsChecking ? (
              <p>正在检查已配置的视觉模型与 DeepSeek OCR 可用状态…</p>
            ) : importCaps ? (
              <div className="note-engine-picker">
                {!pendingIsPdf && (
                  <label className={`note-engine-option ${selectedEngine === "vision" ? "active" : ""}`}>
                    <input
                      type="radio"
                      name="note-import-engine"
                      checked={selectedEngine === "vision"}
                      disabled={!importCaps.vision_available || transcribing}
                      onChange={() => setSelectedEngine("vision")}
                    />
                    <div>
                      <strong>视觉模型防脑补转录（推荐抗潦草手写）</strong>
                      <small>
                        {importCaps.vision_available
                          ? "支持识别连笔字迹与公式上下文，无法确认处自动标出 [模糊] 不瞎猜。"
                          : "当前未配置支持视觉的多模态模型，可去设置添加，或先使用下方 DeepSeek OCR。"}
                      </small>
                      {importCaps.vision_available && importCaps.vision_models.length > 0 && selectedEngine === "vision" && (
                        <select
                          aria-label="选择视觉模型"
                          className="note-engine-model-select"
                          value={selectedVisionRef}
                          disabled={transcribing}
                          onChange={(e) => setSelectedVisionRef(e.target.value)}
                        >
                          {importCaps.vision_models.map((opt) => (
                            <option key={opt.ref} value={opt.ref}>{opt.label}</option>
                          ))}
                        </select>
                      )}
                    </div>
                  </label>
                )}
                <label className={`note-engine-option ${selectedEngine === "deepseek_ocr" || pendingIsPdf ? "active" : ""}`}>
                  <input
                    type="radio"
                    name="note-import-engine"
                    checked={pendingIsPdf || selectedEngine === "deepseek_ocr"}
                    disabled={!importCaps.ocr.available || transcribing}
                    onChange={() => setSelectedEngine("deepseek_ocr")}
                  />
                  <div>
                    <strong>DeepSeek OCR（{pendingIsPdf ? "多页扫描 PDF 专用" : "快且省 · 擅长工整版面与表格"}）</strong>
                    <small>
                      {importCaps.ocr.available
                        ? `上传至 DeepSeek 官方接口（${importCaps.ocr.endpoint_host}）；识别后支持一键看图复核公式。`
                        : importCaps.ocr.reason}
                    </small>
                  </div>
                </label>
              </div>
            ) : null}

            <p>
              本地原文件不会被改动；手写原图会私有留存在当前笔记附件中供随时对照（删除笔记时同步清理），识别结果仅存入个人笔记，不会冒充教材原文证据。
            </p>
            {hasLowResPending && (
              <p className="error-hint">提示：队列中存在分辨率偏低的图片，仍可继续识别，但建议核对公式下标与符号。</p>
            )}
            {importError && <p className="error-hint" role="alert">{importError}</p>}

            <footer>
              <button type="button" className="quiet-button" disabled={transcribing} onClick={clearPendingUploads}>
                取消
              </button>
              {canConfirmTranscribe ? (
                <button
                  type="button"
                  className="primary-button"
                  disabled={transcribing || capsChecking}
                  onClick={() => void confirmHandwritingTranscribe()}
                >
                  <ScanText size={15} />
                  {transcribing
                    ? (pendingUploads.length > 1 ? `正在依次识别并合并 ${pendingUploads.length} 张…` : "正在识别手写内容…")
                    : (pendingIsPdf || selectedEngine === "deepseek_ocr" ? "确认并 OCR 识字" : "确认并开始防脑补转录")}
                </button>
              ) : importCaps && !canConfirmTranscribe ? (
                <button type="button" className="primary-button" onClick={openModelsSettings}>
                  去设置配置模型
                </button>
              ) : null}
            </footer>
          </section>
        )}

        {pendingMarkdownImports && pendingMarkdownImports.length > 0 && (
          <section className="note-import-batch" role="region" aria-label="批量导入 Markdown 笔记">
            <header>
              <strong>准备导入 {pendingMarkdownImports.length} 篇本地笔记</strong>
              <IconButton label="取消批量导入" onClick={() => setPendingMarkdownImports(null)}><X size={16} /></IconButton>
            </header>
            <ul>
              {pendingMarkdownImports.map((item) => (
                <li key={item.filename}>
                  <span>{item.title}</span>
                  <small>{item.filename} · {item.content.length} 字{item.truncated ? `（超长将截取前 ${MAX_NOTE_CONTENT_LENGTH} 字）` : ""}</small>
                </li>
              ))}
            </ul>
            <footer>
              <button
                type="button"
                className="quiet-button"
                disabled={working}
                onClick={() => {
                  const first = pendingMarkdownImports[0];
                  setPendingMarkdownImports(null);
                  setDraft({ ...emptyDraft, scope: activeLibrary ? "library" : "global", markdown: first.markdown });
                  setEditorMode("split");
                }}
              >
                打开第一篇编辑
              </button>
              <button type="button" className="primary-button" disabled={working} onClick={() => void confirmBatchMarkdownImport()}>
                <Check size={15} />{working ? "正在导入…" : `全部导入（${pendingMarkdownImports.length}）`}
              </button>
            </footer>
          </section>
        )}

        {draft && (
          <section className={`note-editor ${editorMode === "split" ? "is-split" : ""} ${(draft.assets.length > 0 || transcriptionMeta) ? "has-ocr-source" : ""}`}>
            <header className="note-editor-toolbar">
              <div className="note-editor-heading">
                <span>{transcriptionMeta ? (transcriptionMeta.engineUsed === "vision" ? "手写防脑补校对草稿" : "手写 OCR 校对草稿") : draft.id ? "编辑笔记" : "写笔记"}</span>
                <h3>{draftTitle || "无标题笔记"}</h3>
              </div>
              <div className="note-editor-toolbar-actions">
                <div className="note-editor-modes" role="tablist" aria-label="编辑与预览模式">
                  <button type="button" role="tab" aria-selected={editorMode === "edit"} className={editorMode === "edit" ? "active" : ""} onClick={() => setEditorMode("edit")}>
                    <Pencil size={14} />编辑
                  </button>
                  <button type="button" role="tab" aria-selected={editorMode === "split"} className={editorMode === "split" ? "active" : ""} title="分栏实时预览（Ctrl+\）" onClick={() => setEditorMode("split")}>
                    <Columns2 size={14} />分栏
                  </button>
                  <button type="button" role="tab" aria-selected={editorMode === "preview"} className={editorMode === "preview" ? "active" : ""} onClick={() => setEditorMode("preview")}>
                    <Eye size={14} />预览
                  </button>
                </div>
                <button
                  className="quiet-button"
                  type="button"
                  disabled={polishing || working || !draft.markdown.trim()}
                  title={canVisualPolish ? "将原始手写照片与当前草稿一起交给视觉模型复核错字与公式" : "仅修错别字与 KaTeX 公式语法，保留 [模糊] 不改动原意"}
                  onClick={() => void polishDraftFormulas()}
                >
                  <Sparkles size={14} />
                  {polishing ? "正在校对公式…" : (canVisualPolish ? "AI 看图复核公式" : "AI 修正公式排版")}
                </button>
                {prePolishMarkdown !== null && (
                  <button className="quiet-button" type="button" onClick={undoPolish}>
                    <RotateCcw size={14} />撤回排版
                  </button>
                )}
                <IconButton label="关闭编辑器" title="关闭编辑器（Esc）" onClick={closeEditor}><X size={18} /></IconButton>
              </div>
            </header>

            {liveQuality && (transcriptionMeta || liveQuality.unclearCount > 0) && (
              <div
                className={
                  liveQuality.level === "high"
                    ? "note-quality-banner note-quality-high"
                    : liveQuality.level === "review"
                      ? "note-quality-banner note-quality-review"
                      : "note-quality-banner note-quality-low"
                }
                role="status"
                aria-label="识别质量校对提示"
              >
                <div>
                  <strong>
                    {liveQuality.level === "high" ? "识别清晰" : liveQuality.level === "review" ? "建议重点复核" : "建议对照原图仔细核对"}
                    {transcriptionMeta ? ` · ${transcriptionMeta.modelLabel}` : ""}
                  </strong>
                  <span>{liveQuality.summary}</span>
                  {(transcriptionMeta?.warnings || []).length > 0 && (
                    <small>{transcriptionMeta!.warnings.join("；")}</small>
                  )}
                </div>
                {liveQuality.unclearCount > 0 && (
                  <button type="button" className="quiet-button" onClick={jumpToNextUnclear}>
                    跳到下一处 [模糊]（{liveQuality.unclearCount}）
                  </button>
                )}
              </div>
            )}

            {(activeDraftAsset || transcriptionMeta?.isPdf) && (
              <div className={`note-ocr-source ${assetZoomed ? "zoomed" : ""}`}>
                <div className="note-ocr-source-head">
                  <span>
                    <ScanText size={14} />
                    {activeDraftAsset
                      ? `手写原图对照（${Math.min(activeDraftAssetIdx + 1, draft.assets.length)}/${draft.assets.length}）：${activeDraftAsset.filename}`
                      : `扫描 PDF 原件：${transcriptionMeta?.pdfFilename}`}
                  </span>
                  {activeDraftAsset && (
                    <div>
                      <button type="button" className="quiet-button" onClick={() => setAssetZoomed((z) => !z)}>
                        {assetZoomed ? <><Minimize2 size={13} />收起原图</> : <><Maximize2 size={13} />放大原图</>}
                      </button>
                      <button type="button" className="quiet-button" onClick={() => removeDraftAsset(activeDraftAsset)}>
                        <Trash2 size={13} />移除此图
                      </button>
                    </div>
                  )}
                </div>
                {activeDraftAsset ? (
                  <>
                    <img
                      src={api.noteAssetUrl(activeDraftAsset.asset_id, activeDraftAsset.scope)}
                      alt={`手写原图：${activeDraftAsset.filename}`}
                      className="note-ocr-thumb"
                    />
                    {draft.assets.length > 1 && (
                      <div className="note-ocr-gallery" role="tablist" aria-label="切换手写原图">
                        {draft.assets.map((asset, idx) => (
                          <button
                            key={asset.asset_id}
                            type="button"
                            role="tab"
                            aria-selected={idx === activeDraftAssetIdx}
                            className={`note-ocr-gallery-item ${idx === activeDraftAssetIdx ? "active" : ""}`}
                            onClick={() => setActiveDraftAssetIdx(idx)}
                          >
                            第 {idx + 1} 张 · {asset.filename}
                          </button>
                        ))}
                      </div>
                    )}
                  </>
                ) : (
                  <p className="note-ocr-pdf-hint">
                    已从扫描 PDF「{transcriptionMeta?.pdfFilename}」提取文字与公式，请核对下方 Markdown 并保存。
                  </p>
                )}
              </div>
            )}

            <div className={editorMode === "split" ? "note-editor-body mode-split" : "note-editor-body"}>
              {editorMode !== "preview" && (
                <textarea
                  ref={textareaRef}
                  aria-label="笔记正文"
                  className="note-body"
                  autoFocus
                  value={draft.markdown}
                  disabled={working}
                  onKeyDown={handleEditorKeyDown}
                  placeholder={"# 标题\n\n写下你的想法、公式推导或摘录…（支持 Markdown 与 $LaTeX$，Ctrl+\\ 切换分栏预览）"}
                  onChange={(event) => setDraft({ ...draft, markdown: event.target.value })}
                />
              )}
              {editorMode !== "edit" && (
                <article className="note-preview reader-prose" aria-label="笔记实时预览">
                  <NoteMarkdownPreview markdown={debouncedPreviewMarkdown || "*还没有内容。*"} />
                </article>
              )}
            </div>

            <footer className="note-editor-footer">
              {documents.length > 0 && (
                <details className="note-references">
                  <summary><BookOpen size={16} />关联资料{draft.references.length ? `（${draft.references.length}）` : ""}</summary>
                  <div className="note-reference-list">
                    {documents.slice(0, 100).map((doc) => (
                      <label key={doc.document_id}>
                        <input type="checkbox" checked={draft.references.some((ref) => ref.document_id === doc.document_id)} disabled={working} onChange={() => toggleReference(doc.document_id, doc.title)} />
                        <span>{doc.title}</span>
                      </label>
                    ))}
                  </div>
                </details>
              )}
              <span className={"note-editor-hint " + (draftContentLength > MAX_NOTE_CONTENT_LENGTH ? "over-limit" : "")}>
                {draftContentLength >= 15000 ? `${draftContentLength}/${MAX_NOTE_CONTENT_LENGTH}` : "已自动暂存 · Ctrl+\\ 分栏"}
              </span>
              <button className="primary-button" title="Ctrl+Enter 保存" disabled={working || draftContentLength > MAX_NOTE_CONTENT_LENGTH} onClick={() => void saveNote()}>
                <Check size={16} />保存笔记
              </button>
            </footer>
          </section>
        )}

        {!draft && viewingNote && (
          <article className="note-reader" aria-label="笔记阅读视图">
            <header className="note-reader-header">
              <div>
                <span>{viewingNote.scope === "global" ? "全局笔记" : "当前资料库笔记"}</span>
                <h3><MemoNoteMathText text={viewingNote.title} /></h3>
              </div>
              <div className="note-reader-actions">
                <button className="quiet-button" type="button" onClick={() => void exportNoteMarkdown(viewingNote)}>
                  <Download size={15} />导出 .md
                </button>
                <button
                  className="quiet-button"
                  type="button"
                  disabled={generatingNoteQuiz}
                  onClick={async () => {
                    if (generatingNoteQuiz) return;
                    setGeneratingNoteQuiz(true);
                    setError("");
                    try {
                      const result = await api.generateQuizFromNotes({
                        note_ids: [viewingNote.id],
                        topic: viewingNote.title,
                        count: 3,
                      });
                      if (result.question_ids?.length) {
                        const practice = await api.startPractice(undefined, result.question_ids, "practice");
                        navigate(`/practice/${practice.practice_session_id}`);
                        return;
                      }
                      practiceFromNote(viewingNote.title, viewingNote.content);
                    } catch {
                      practiceFromNote(viewingNote.title, viewingNote.content);
                    } finally {
                      setGeneratingNoteQuiz(false);
                    }
                  }}
                >
                  <Sparkles size={15} />{generatingNoteQuiz ? "正在出题…" : "出巩固题"}
                </button>
                <button className="quiet-button" type="button" onClick={() => startEdit(viewingNote)}>
                  <Pencil size={15} />编辑笔记
                </button>
                <IconButton label="关闭阅读视图" onClick={() => { setViewingNote(null); setViewerAssetIndex(null); }}><X size={18} /></IconButton>
              </div>
            </header>

            {(viewingNote.assets || []).length > 0 && (
              <section className="note-reader-assets" aria-label="关联手写原图">
                <div className="note-reader-assets-head">
                  <span><ImageIcon size={14} />手写原图（{viewingNote.assets!.length} 张，点击放大对照）</span>
                  {viewerAssetIndex !== null && (
                    <button type="button" className="quiet-button" onClick={() => setViewerAssetIndex(null)}>
                      <Minimize2 size={13} />收起大图
                    </button>
                  )}
                </div>
                <div className="note-reader-assets-grid">
                  {viewingNote.assets!.map((asset, idx) => (
                    <button
                      key={asset.asset_id}
                      type="button"
                      className={`note-reader-asset-card ${viewerAssetIndex === idx ? "active" : ""}`}
                      onClick={() => setViewerAssetIndex(viewerAssetIndex === idx ? null : idx)}
                    >
                      <img src={api.noteAssetUrl(asset.asset_id, asset.scope)} alt={`关联手写原图：${asset.filename}`} />
                      <span>第 {idx + 1} 张 · {asset.filename}</span>
                    </button>
                  ))}
                </div>
                {viewerAssetIndex !== null && viewingNote.assets![viewerAssetIndex] && (
                  <div className="note-reader-asset-lightbox">
                    <img
                      src={api.noteAssetUrl(viewingNote.assets![viewerAssetIndex].asset_id, viewingNote.assets![viewerAssetIndex].scope)}
                      alt={`放大查看手写原图：${viewingNote.assets![viewerAssetIndex].filename}`}
                    />
                  </div>
                )}
              </section>
            )}

            <div className="note-preview reader-prose">
              <NoteMarkdownPreview markdown={viewingNote.content} />
            </div>
            {(viewingNote.references || []).length > 0 && (
              <footer className="note-reader-footer">
                <BookOpen size={15} />
                {(viewingNote.references || []).map((ref) => (
                  <button
                    key={`${ref.document_id}:${ref.chunk_id || ""}`}
                    className="text-link"
                    type="button"
                    onClick={() => navigate(readerLocation({ document_id: ref.document_id, chunk_id: ref.chunk_id, collection: "material" }) || "/library")}
                  >
                    {ref.title}
                  </button>
                ))}
              </footer>
            )}
          </article>
        )}

        {loading ? <LoadingState label="正在读取笔记…" state="reading" /> : (
          <div className="notes-list">
            {filtered.map((item) => (
              <article key={item.id} className={viewingNote?.id === item.id ? "is-viewing" : undefined}>
                <div className="note-item-head">
                  {item.pinned && <Pin size={14} className="note-pin-mark" aria-hidden="true" />}
                  <button
                    type="button"
                    className="note-card-trigger"
                    onClick={() => {
                      setDraft(null);
                      setViewingNote(item);
                      setViewerAssetIndex(null);
                    }}
                  >
                    <h3><MathText text={item.title} /></h3>
                  </button>
                  {(item.assets || []).length > 0 && (
                    <span className="note-card-assets-badge">
                      <ImageIcon size={12} />含 {item.assets!.length} 张原图
                    </span>
                  )}
                  <span className="note-item-meta">{item.scope === "global" ? "全局" : "本资料库"}</span>
                </div>
                <p
                  className="note-card-excerpt"
                  onClick={() => {
                    setDraft(null);
                    setViewingNote(item);
                    setViewerAssetIndex(null);
                  }}
                >
                  <MathText text={item.content} />
                </p>
                {(item.references || []).length > 0 && (
                  <div className="note-item-refs">
                    <BookOpen size={16} />
                    {(item.references || []).map((ref) => (
                      <button
                        key={`${ref.document_id}:${ref.chunk_id || ""}`}
                        className="text-link"
                        type="button"
                        onClick={() => navigate(readerLocation({ document_id: ref.document_id, chunk_id: ref.chunk_id, collection: "material" }) || "/library")}
                      >
                        {ref.title}
                      </button>
                    ))}
                  </div>
                )}
                <div className="note-item-actions">
                  <small>更新于 {new Date(item.updated_at).toLocaleString("zh-CN")}</small>
                  <div>
                    <IconButton label={item.pinned ? "取消置顶" : "置顶"} className={item.pinned ? "active" : ""} onClick={() => void togglePin(item)}><Pin size={16} /></IconButton>
                    <IconButton label="导出 .md" onClick={() => void exportNoteMarkdown(item)}><Download size={16} /></IconButton>
                    <IconButton label="基于此笔记出题" onClick={() => practiceFromNote(item.title, item.content)}><ClipboardList size={16} /></IconButton>
                    <IconButton label="编辑" onClick={() => startEdit(item)}><Pencil size={16} /></IconButton>
                    <IconButton label="删除" onClick={() => void removeNote(item)}><Trash2 size={16} /></IconButton>
                  </div>
                </div>
              </article>
            ))}
            {!filtered.length && (query
              ? <p className="settings-empty">没有匹配的笔记。</p>
              : (
                <EmptyState
                  title="还没有笔记"
                  description="记录你的思考、公式推导和手写笔记拍照识字。笔记可关联资料、保留手写原图并导出 Markdown，也能一键生成自测题。"
                  state="journaling"
                  action={
                    <div className="library-empty-actions">
                      <button className="primary-button" type="button" onClick={startNew}><Plus size={16} />写第一条笔记</button>
                      <button className="quiet-button" type="button" onClick={() => importInputRef.current?.click()}><FileUp size={16} />导入笔记或手写照片</button>
                    </div>
                  }
                />
              ))}
          </div>
        )}

        {managerOpen && <MemoryManagerDialog memoryEnabled={settings?.preferences.memory.enabled ?? true} onClose={() => { setManagerOpen(false); void loadNotes(); }} />}
      </div>
    </section>
  );
}
