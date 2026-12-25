import { readerLocation } from "../lib/documentLinks";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, Check, Eye, Pencil, Pin, Plus, Trash2, X } from "lucide-react";
import { useNavigate, useOutletContext } from "react-router-dom";
import ReactMarkdown from "react-markdown";

import { api } from "../lib/api";
import { MARKDOWN_REHYPE_PLUGINS, MARKDOWN_REMARK_PLUGINS, normalizeMathDelimiters } from "../lib/markdownMath";
import { MathText } from "../components/MathText";
import type { AppOutletContext } from "../components/AppShell";
import { IconButton, EmptyState, LoadingState } from "../components/common";
import { MemoryManagerDialog } from "../components/MemoryManagerDialog";
import { SearchField } from "../ui";
import { useConfirm } from "../ui/Modal";
import type { PersonalKnowledgeItem } from "../types";
import { userMessageFor } from "../lib/errorHints";

interface NoteDraft {
  id: string;
  revision: number;
  scope: "global" | "library";
  markdown: string;
  pinned: boolean;
  references: Array<{ document_id: string; chunk_id?: string; title: string; page?: number }>;
}

const emptyDraft: NoteDraft = { id: "", revision: 0, scope: "library", markdown: "", pinned: false, references: [] };
const NOTE_DRAFT_PREFIX = "bobodan:note-draft:";
/** 新笔记的草稿槽位：同一个资料库里同时只会写一篇新笔记。 */
const NEW_NOTE_DRAFT_ID = "new";
const MAX_NOTE_CONTENT_LENGTH = 5000;

/** 草稿**按笔记隔离**（F01）：资料库 + 笔记 id（新笔记用 new 槽位）。 */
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

/** 笔记以 Markdown 正文为主角；第一行 `# 标题` 自动提取为标题。 */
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

/** P5G.5 体验整改：个人笔记一级入口，沉浸式 Markdown 编辑（非填表）。 */
export function NotesPage() {
  const navigate = useNavigate();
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
  const [preview, setPreview] = useState(false);
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [managerOpen, setManagerOpen] = useState(false);
  const { confirm, confirmElement } = useConfirm();

  async function loadNotes() {
    setLoading(true);
    setError("");
    try {
      const result = await api.memoryKnowledge();
      setNotes(result.items);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法读取笔记。");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void loadNotes(); }, []);

  /** 落盘一篇草稿：有内容才写，**空草稿要删掉旧记录**（F01：清空后不许把旧正文找回来）。 */
  const persistDraft = useCallback((next: NoteDraft | null) => {
    if (!next) return;
    const key = noteDraftKey(draftLibraryId, next.id || NEW_NOTE_DRAFT_ID);
    try {
      if (hasDraftContent(next)) window.localStorage.setItem(key, JSON.stringify(next));
      else window.localStorage.removeItem(key);
    } catch {
      // 隐私模式等写不了 localStorage：不能因此影响编辑。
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

  // F01 第三条：250ms 防抖窗口内刷新或关掉页面时，**浏览器不会等组件卸载** ——
  // 页面生命周期事件里必须同步落一次盘，卸载清理只能算正常路由切换的兜底。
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
    persistDraft(latestDraftRef.current); // 切换前先把上一篇的草稿落盘（F01）
    setDraft(readSavedDraft(noteDraftKey(draftLibraryId, NEW_NOTE_DRAFT_ID)) || { ...emptyDraft, scope: activeLibrary ? "library" : "global" });
    setPreview(false);
    setError("");
    setNotice("");
  }

  function startEdit(item: PersonalKnowledgeItem) {
    persistDraft(latestDraftRef.current); // 切换前落盘，别让上一篇的未保存内容被顶掉（F01）
    // F01 第一条：这篇笔记**自己有草稿就优先恢复草稿** —— 不拿服务端旧正文把它盖掉。
    const saved = readSavedDraft(storageKeyFor(item));
    if (saved && hasDraftContent(saved)) {
      setDraft(saved);
      setPreview(false);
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
    setPreview(false);
    setError("");
    setNotice("");
  }

  function closeEditor() {
    persistDraft(draft);
    setNotice(draft && hasDraftContent(draft) ? "草稿已保留，点“写笔记”可以继续。" : "");
    setDraft(null);
    setPreview(false);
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
      if (draft.id) {
        await api.updateMemoryKnowledge(draft.id, draft.revision, {
          title: title.trim(),
          content: content.trim(),
          pinned: draft.pinned,
          references: draft.references,
        });
      } else {
        await api.createMemoryKnowledge({
          scope: draft.scope,
          kind: "course_insight",
          title: title.trim(),
          content: content.trim(),
          pinned: draft.pinned,
          references: draft.references,
        });
      }
      window.localStorage.removeItem(storageKeyFor(draft));
      latestDraftRef.current = null;
      setDraft(null);
      setPreview(false);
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
      window.localStorage.removeItem(storageKeyFor(item)); // 笔记没了，草稿也别留着
      await loadNotes();
    } catch (reason) {
      setError(userMessageFor(reason, "删除失败。"));
    }
  }

  return (
    <section className="page-scroll">
      {confirmElement}
      <div className="page-container notes-container">
      <header className="notes-header">
        <div>
          <h2>我的笔记</h2>
        </div>
        <div className="notes-header-actions">
          <SearchField className="notes-search" value={query} onChange={setQuery} placeholder="搜索笔记" ariaLabel="搜索笔记" />
          <button className="quiet-button" onClick={() => setManagerOpen(true)}>管理全部</button>
          <button className="primary-button" onClick={startNew}><Plus size={16} />写笔记</button>
        </div>
      </header>

      {error && <div className="settings-error">{error}</div>}
      {notice && <div className="settings-notice"><Check size={16} />{notice}</div>}

      {draft && (
        <section className="note-editor">
          <header className="note-editor-toolbar">
            <div className="note-editor-heading">
              <span>{draft.id ? "编辑笔记" : "写笔记"}</span>
              <h3>{draftTitle || "无标题笔记"}</h3>
            </div>
            <div className="note-editor-toolbar-actions">
              <button className="quiet-button" type="button" onClick={() => setPreview((value) => !value)}><Eye size={16} />{preview ? "编辑" : "预览"}</button>
              <IconButton label="关闭编辑器" title="关闭编辑器（Esc）" onClick={closeEditor}><X size={18} /></IconButton>
            </div>
          </header>
          {preview ? (
            <article className="note-preview reader-prose"><ReactMarkdown remarkPlugins={MARKDOWN_REMARK_PLUGINS} rehypePlugins={MARKDOWN_REHYPE_PLUGINS}>{normalizeMathDelimiters(draft.markdown || "*还没有内容。*")}</ReactMarkdown></article>
          ) : (
            <textarea aria-label="笔记正文" className="note-body" autoFocus value={draft.markdown} disabled={working} onKeyDown={handleEditorKeyDown} placeholder={"# 标题\n\n写下你的想法、结论或摘录…（支持 Markdown）"} onChange={(event) => setDraft({ ...draft, markdown: event.target.value })} />
          )}
          <footer className="note-editor-footer">
            {documents.length > 0 && (
              <details className="note-references">
                <summary><BookOpen size={16} />关联资料{draft.references.length ? `（${draft.references.length}）` : ""}</summary>
                <div className="note-reference-list">
                  {documents.slice(0, 100).map((doc) => (
                    <label key={doc.document_id}><input type="checkbox" checked={draft.references.some((ref) => ref.document_id === doc.document_id)} disabled={working} onChange={() => toggleReference(doc.document_id, doc.title)} /><span>{doc.title}</span></label>
                  ))}
                </div>
              </details>
            )}
            <span className={"note-editor-hint " + (draftContentLength > MAX_NOTE_CONTENT_LENGTH ? "over-limit" : "")}>{draftContentLength >= 4000 ? `${draftContentLength}/${MAX_NOTE_CONTENT_LENGTH}` : "已自动暂存"}</span>
            <button className="primary-button" title="Ctrl+Enter 保存" disabled={working || draftContentLength > MAX_NOTE_CONTENT_LENGTH} onClick={() => void saveNote()}><Check size={16} />保存笔记</button>
          </footer>
        </section>
      )}

      {loading ? <LoadingState label="正在读取笔记…" state="reading" /> : (
        <div className="notes-list">
          {filtered.map((item) => (
            <article key={item.id}>
              <div className="note-item-head">
                <IconButton label={item.pinned ? "取消置顶" : "置顶"} className={item.pinned ? "active" : ""} onClick={() => void togglePin(item)}><Pin size={16} /></IconButton>
                <h3><MathText text={item.title} /></h3>
                <span className="note-item-meta">{item.scope === "global" ? "全局" : "本资料库"}</span>
              </div>
              <p><MathText text={item.content} /></p>
              {(item.references || []).length > 0 && (
                <div className="note-item-refs">
                  <BookOpen size={16} />
                  {(item.references || []).map((ref) => <button key={`${ref.document_id}:${ref.chunk_id || ""}`} className="text-link" type="button" onClick={() => navigate(readerLocation({ document_id: ref.document_id, chunk_id: ref.chunk_id, collection: "material" }) || "/library")}>{ref.title}</button>)}
                </div>
              )}
              <div className="note-item-actions">
                <small>更新于 {new Date(item.updated_at).toLocaleString("zh-CN")}</small>
                <div>
                  <IconButton label="编辑" onClick={() => startEdit(item)}><Pencil size={16} /></IconButton>
                  <IconButton label="删除" onClick={() => void removeNote(item)}><Trash2 size={16} /></IconButton>
                </div>
              </div>
            </article>
          ))}
          {!filtered.length && (query
            ? <p className="settings-empty">没有匹配的笔记。</p>
            : <EmptyState title="还没有笔记" description="记录你的思考、结论和摘录。笔记可关联资料，阅读原文时也能看到。" state="journaling" action={<button className="primary-button" onClick={startNew}><Plus size={16} />写第一条笔记</button>} />)}
        </div>
      )}

      {managerOpen && <MemoryManagerDialog memoryEnabled={settings?.preferences.memory.enabled ?? true} onClose={() => { setManagerOpen(false); void loadNotes(); }} />}
      </div>
    </section>
  );
}
