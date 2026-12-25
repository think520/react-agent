import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen, Check, Columns2, Eye, FileUp, Maximize2, Minimize2, Pencil, Pin, Plus,
  RotateCcw, ScanText, Sparkles, Trash2, X,
} from "lucide-react";
import { useLocation, useNavigate, useOutletContext } from "react-router-dom";
import ReactMarkdown from "react-markdown";

import { api } from "../lib/api";
import { readerLocation } from "../lib/documentLinks";
import { userMessageFor } from "../lib/errorHints";
import { MARKDOWN_REHYPE_PLUGINS, MARKDOWN_REMARK_PLUGINS, normalizeMathDelimiters } from "../lib/markdownMath";
import { MathText } from "../components/MathText";
import type { AppOutletContext } from "../components/AppShell";
import { IconButton, EmptyState, LoadingState } from "../components/common";
import { MemoryManagerDialog } from "../components/MemoryManagerDialog";
import { useHandoffStore } from "../stores/handoffStore";
import { SearchField } from "../ui";
import { useConfirm } from "../ui/Modal";
import type { OcrCapabilityStatus, PersonalKnowledgeItem } from "../types";

interface NoteDraft {
  id: string;
  revision: number;
  scope: "global" | "library";
  markdown: string;
  pinned: boolean;
  references: Array<{ document_id: string; chunk_id?: string; title: string; page?: number }>;
}

interface PendingMarkdownImport {
  filename: string;
  title: string;
  content: string;
  markdown: string;
  truncated: boolean;
}

interface OcrSourcePreview {
  filename: string;
  imageUrl: string | null;
  isPdf: boolean;
  warnings: string[];
}

type EditorMode = "edit" | "split" | "preview";

const emptyDraft: NoteDraft = { id: "", revision: 0, scope: "library", markdown: "", pinned: false, references: [] };
const NOTE_DRAFT_PREFIX = "bobodan:note-draft:";
const NEW_NOTE_DRAFT_ID = "new";
const MAX_NOTE_CONTENT_LENGTH = 5000;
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
    return value ? JSON.parse(value) as NoteDraft : null;
  } catch {
    return null;
  }
}

function hasDraftContent(draft: NoteDraft): boolean {
  return Boolean(draft.markdown.trim() || draft.references.length || draft.pinned);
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

/** P5G.5 + Wave B2：个人笔记一级入口 — 阅读视图、分栏 KaTeX 编辑、Markdown 导入与手写 OCR 校对。 */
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
  const [editorMode, setEditorMode] = useState<EditorMode>("edit");
  const [viewingNote, setViewingNote] = useState<PersonalKnowledgeItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [managerOpen, setManagerOpen] = useState(false);
  const importInputRef = useRef<HTMLInputElement>(null);

  // Batch Markdown import confirmation
  const [pendingMarkdownImports, setPendingMarkdownImports] = useState<PendingMarkdownImport[] | null>(null);

  // Explicit HITL DeepSeek OCR confirmation for handwritten photos / GoodNotes PDF
  const [pendingOcrFile, setPendingOcrFile] = useState<File | null>(null);
  const [ocrCapability, setOcrCapability] = useState<OcrCapabilityStatus | null>(null);
  const [ocrChecking, setOcrChecking] = useState(false);
  const [ocrRunning, setOcrRunning] = useState(false);
  const [ocrError, setOcrError] = useState("");

  // Handwritten OCR proofread state
  const [ocrPreview, setOcrPreview] = useState<OcrSourcePreview | null>(null);
  const [ocrZoomed, setOcrZoomed] = useState(false);
  const [polishing, setPolishing] = useState(false);
  const [prePolishMarkdown, setPrePolishMarkdown] = useState<string | null>(null);

  const { confirm, confirmElement } = useConfirm();

  const clearOcrPreview = useCallback(() => {
    setOcrPreview((current) => {
      if (current?.imageUrl) URL.revokeObjectURL(current.imageUrl);
      return null;
    });
    setOcrZoomed(false);
    setPrePolishMarkdown(null);
  }, []);

  useEffect(() => () => {
    setOcrPreview((current) => {
      if (current?.imageUrl) URL.revokeObjectURL(current.imageUrl);
      return null;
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

  function startNew() {
    persistDraft(latestDraftRef.current);
    clearOcrPreview();
    setViewingNote(null);
    setPendingMarkdownImports(null);
    setDraft(readSavedDraft(noteDraftKey(draftLibraryId, NEW_NOTE_DRAFT_ID)) || { ...emptyDraft, scope: activeLibrary ? "library" : "global" });
    setEditorMode("edit");
    setError("");
    setNotice("");
  }

  function startEdit(item: PersonalKnowledgeItem) {
    persistDraft(latestDraftRef.current);
    clearOcrPreview();
    setViewingNote(null);
    setPendingMarkdownImports(null);
    const saved = readSavedDraft(storageKeyFor(item));
    if (saved && hasDraftContent(saved)) {
      setDraft(saved);
      setEditorMode("edit");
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
    });
    setEditorMode("edit");
    setError("");
    setNotice("");
  }

  function closeEditor() {
    persistDraft(draft);
    clearOcrPreview();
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

  async function openOcrConfirmation(file: File) {
    setPendingOcrFile(file);
    setOcrError("");
    setOcrChecking(true);
    try {
      const status = await api.ocrStatus();
      setOcrCapability(status);
    } catch (reason) {
      setOcrCapability(null);
      setOcrError(userMessageFor(reason, "暂时无法检查 DeepSeek OCR 配置状态。"));
    } finally {
      setOcrChecking(false);
    }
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
        clearOcrPreview();
        setViewingNote(null);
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
        void openOcrConfirmation(ocrFiles[0]);
      }
      return;
    }

    if (ocrFiles.length > 0) {
      if (ocrFiles.length > 1) {
        setNotice(`已选中 ${ocrFiles.length} 份手写图片/扫描件，先逐份确认并校对「${ocrFiles[0].name}」。`);
      }
      void openOcrConfirmation(ocrFiles[0]);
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

  async function confirmOcrNoteImport() {
    if (!pendingOcrFile || ocrRunning) return;
    setOcrRunning(true);
    setOcrError("");
    try {
      const result = await api.ocrChatAttachment(pendingOcrFile, {
        confirmed: true,
        purpose: "rich_layout_recognition",
      });
      const text = (result.attachment.text || "").trim();
      const title = stripExt(pendingOcrFile.name);
      const markdown = text.startsWith("# ") ? text : `# ${title}\n\n${text}`;
      const ext = fileExt(pendingOcrFile.name);
      const isImage = OCR_IMAGE_EXTS.has(ext) || pendingOcrFile.type.startsWith("image/");
      const imageUrl = isImage ? URL.createObjectURL(pendingOcrFile) : null;

      persistDraft(latestDraftRef.current);
      clearOcrPreview();
      setViewingNote(null);
      setPendingMarkdownImports(null);
      setOcrPreview({
        filename: pendingOcrFile.name,
        imageUrl,
        isPdf: ext === "pdf" || pendingOcrFile.type === "application/pdf",
        warnings: result.attachment.warnings || [],
      });
      setDraft({
        ...emptyDraft,
        scope: activeLibrary ? "library" : "global",
        markdown,
      });
      setEditorMode("split");
      setPendingOcrFile(null);
      setNotice("DeepSeek OCR 已识别手写内容，请对照左侧原图校对公式与文字后保存。");
    } catch (reason) {
      setOcrError(userMessageFor(reason, "DeepSeek OCR 识别失败，请稍后重试。"));
    } finally {
      setOcrRunning(false);
    }
  }

  async function polishDraftFormulas() {
    if (!draft || !draft.markdown.trim() || polishing) return;
    setPolishing(true);
    setError("");
    const snapshot = draft.markdown;
    try {
      const result = await api.polishNoteFormula(draft.markdown);
      setPrePolishMarkdown(snapshot);
      setDraft((current) => (current ? { ...current, markdown: result.markdown } : current));
      setEditorMode("split");
      setNotice("已完成公式与排版校对（仅修语法不改原意，可点击「撤回排版」还原）。");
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
        });
        savedItem = res.item || null;
      }
      window.localStorage.removeItem(storageKeyFor(draft));
      latestDraftRef.current = null;
      clearOcrPreview();
      setDraft(null);
      setEditorMode("edit");
      if (savedItem?.id) setViewingNote(savedItem);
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
    if (!(await confirm({ title: `删除笔记“${item.title}”？`, detail: "删除后无法恢复。", confirmLabel: "删除笔记", danger: true }))) return;
    try {
      await api.deleteMemoryKnowledge(item.id);
      window.localStorage.removeItem(storageKeyFor(item));
      if (viewingNote?.id === item.id) setViewingNote(null);
      await loadNotes();
    } catch (reason) {
      setError(userMessageFor(reason, "删除失败。"));
    }
  }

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
            <button className="primary-button" type="button" onClick={startNew}><Plus size={16} />写笔记</button>
          </div>
        </header>

        {error && <div className="settings-error">{error}</div>}
        {notice && <div className="settings-notice"><Check size={16} />{notice}</div>}

        {pendingOcrFile && (
          <section
            className="web-consent-card hitl-card pending"
            data-state={ocrCapability && !ocrCapability.available ? "rejected" : "pending"}
            role="region"
            aria-label="手写笔记 DeepSeek OCR 确认"
          >
            <header>
              <span><ScanText size={15} />手写笔记 / 扫描件 DeepSeek OCR 识字</span>
              <strong className="hitl-status-pill">
                {ocrChecking
                  ? "正在检查配置"
                  : ocrCapability && !ocrCapability.available
                    ? "需先配置 DeepSeek"
                    : "需明确确认后上传"}
              </strong>
            </header>
            {ocrChecking ? (
              <p>正在检查 DeepSeek API Key 与 OCR 可用状态…</p>
            ) : ocrCapability?.available ? (
              <>
                <p>
                  确认后将把「{pendingOcrFile.name}」上传至 DeepSeek 官方接口（{ocrCapability.endpoint_host}）识别手写文字与数学公式。
                  本地原图/PDF 不会被修改，识别结果会进入校对草稿（由你核对后再存入个人笔记，不会冒充原文证据）。
                </p>
                <blockquote>{pendingOcrFile.name}</blockquote>
              </>
            ) : ocrCapability ? (
              <>
                <p>{ocrCapability.reason}</p>
                {ocrCapability.action && <p>{ocrCapability.action}</p>}
              </>
            ) : null}
            {ocrError && <p className="error-hint" role="alert">{ocrError}</p>}
            <footer>
              <button type="button" className="quiet-button" disabled={ocrRunning} onClick={() => setPendingOcrFile(null)}>
                取消
              </button>
              {ocrCapability?.available ? (
                <button
                  type="button"
                  className="primary-button"
                  disabled={ocrRunning || ocrChecking}
                  onClick={() => void confirmOcrNoteImport()}
                >
                  <ScanText size={15} />{ocrRunning ? "正在识别手写内容…" : "确认并 OCR 识字"}
                </button>
              ) : ocrCapability && !ocrCapability.available ? (
                <button type="button" className="primary-button" onClick={openModelsSettings}>
                  去设置 DeepSeek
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
          <section className={`note-editor ${editorMode === "split" ? "is-split" : ""} ${ocrPreview ? "has-ocr-source" : ""}`}>
            <header className="note-editor-toolbar">
              <div className="note-editor-heading">
                <span>{ocrPreview ? "手写 OCR 校对草稿" : draft.id ? "编辑笔记" : "写笔记"}</span>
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
                  title="仅修 OCR 错别字与 KaTeX 公式语法，不改动原意"
                  onClick={() => void polishDraftFormulas()}
                >
                  <Sparkles size={14} />{polishing ? "正在校对公式…" : "AI 修正公式排版"}
                </button>
                {prePolishMarkdown !== null && (
                  <button className="quiet-button" type="button" onClick={undoPolish}>
                    <RotateCcw size={14} />撤回排版
                  </button>
                )}
                <IconButton label="关闭编辑器" title="关闭编辑器（Esc）" onClick={closeEditor}><X size={18} /></IconButton>
              </div>
            </header>

            {ocrPreview && (
              <div className={`note-ocr-source ${ocrZoomed ? "zoomed" : ""}`}>
                <div className="note-ocr-source-head">
                  <span><ScanText size={14} />原件对照：{ocrPreview.filename}</span>
                  {ocrPreview.imageUrl && (
                    <button type="button" className="quiet-button" onClick={() => setOcrZoomed((z) => !z)}>
                      {ocrZoomed ? <><Minimize2 size={13} />收起原图</> : <><Maximize2 size={13} />放大原图</>}
                    </button>
                  )}
                </div>
                {ocrPreview.imageUrl ? (
                  <img src={ocrPreview.imageUrl} alt={`手写原图：${ocrPreview.filename}`} className="note-ocr-thumb" />
                ) : (
                  <p className="note-ocr-pdf-hint">
                    已从扫描 PDF「{ocrPreview.filename}」提取文字与公式{ocrPreview.warnings.includes("ocr_page_truncated") ? "（部分超长页已截断）" : ""}，请核对下方 Markdown 并保存。
                  </p>
                )}
              </div>
            )}

            <div className={editorMode === "split" ? "note-editor-body mode-split" : "note-editor-body"}>
              {editorMode !== "preview" && (
                <textarea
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
                  <ReactMarkdown remarkPlugins={MARKDOWN_REMARK_PLUGINS} rehypePlugins={MARKDOWN_REHYPE_PLUGINS}>
                    {normalizeMathDelimiters(draft.markdown || "*还没有内容。*")}
                  </ReactMarkdown>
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
                {draftContentLength >= 4000 ? `${draftContentLength}/${MAX_NOTE_CONTENT_LENGTH}` : "已自动暂存 · Ctrl+\\ 分栏"}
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
                <h3><MathText text={viewingNote.title} /></h3>
              </div>
              <div className="note-reader-actions">
                <button className="quiet-button" type="button" onClick={() => practiceFromNote(viewingNote.title, viewingNote.content)}>
                  <Sparkles size={15} />基于这篇笔记出题
                </button>
                <button className="quiet-button" type="button" onClick={() => startEdit(viewingNote)}>
                  <Pencil size={15} />编辑笔记
                </button>
                <IconButton label="关闭阅读视图" onClick={() => setViewingNote(null)}><X size={18} /></IconButton>
              </div>
            </header>
            <div className="note-preview reader-prose">
              <ReactMarkdown remarkPlugins={MARKDOWN_REMARK_PLUGINS} rehypePlugins={MARKDOWN_REHYPE_PLUGINS}>
                {normalizeMathDelimiters(viewingNote.content)}
              </ReactMarkdown>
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
                  <IconButton label={item.pinned ? "取消置顶" : "置顶"} className={item.pinned ? "active" : ""} onClick={() => void togglePin(item)}><Pin size={16} /></IconButton>
                  <button
                    type="button"
                    className="note-card-trigger"
                    onClick={() => {
                      setDraft(null);
                      setViewingNote(item);
                    }}
                  >
                    <h3><MathText text={item.title} /></h3>
                  </button>
                  <span className="note-item-meta">{item.scope === "global" ? "全局" : "本资料库"}</span>
                </div>
                <p
                  className="note-card-excerpt"
                  onClick={() => {
                    setDraft(null);
                    setViewingNote(item);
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
                    <IconButton label="基于此笔记出题" onClick={() => practiceFromNote(item.title, item.content)}><Sparkles size={16} /></IconButton>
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
                  description="记录你的思考、公式推导和手写笔记拍照识字。笔记可关联资料，也能一键生成自测题。"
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
