import { useCallback, useEffect, useMemo, useState } from "react";
import { AtSign, Bookmark, ExternalLink, Image, Pin, Plus, Search, X } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { api } from "../../lib/api";
import { setReferences, useChatUiStore } from "../../stores/chatStore";
import { notifyError, notifyInfo } from "../../stores/noticeStore";
import { useUiStore } from "../../stores/uiStore";
import type { LibrarySummary, PersonalKnowledgeItem } from "../../types";

export interface ChatWorkspaceNotesTabProps {
  activeLibrary: LibrarySummary | null;
  activeNoteId?: string | null;
  previewDocument?: { documentId: string; title: string } | null;
  onOpenNote: (note: PersonalKnowledgeItem) => void;
}

export function ChatWorkspaceNotesTab({
  activeLibrary,
  activeNoteId,
  previewDocument,
  onOpenNote,
}: ChatWorkspaceNotesTabProps) {
  const navigate = useNavigate();
  const notesRevision = useUiStore((state) => state.notesRevision);
  const bumpNotesRevision = useUiStore((state) => state.bumpNotesRevision);
  const [notes, setNotes] = useState<PersonalKnowledgeItem[]>([]);
  const [relatedNotes, setRelatedNotes] = useState<PersonalKnowledgeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [quickTitle, setQuickTitle] = useState("");
  const [quickContent, setQuickContent] = useState("");
  const [linkPreviewDoc, setLinkPreviewDoc] = useState(true);
  const [saving, setSaving] = useState(false);

  const loadNotes = useCallback(async () => {
    setLoading(true);
    try {
      const result = await api.memoryKnowledge("all", "");
      setNotes(result.items || []);
    } catch {
      setNotes([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadNotes();
  }, [loadNotes, activeLibrary?.library_id, notesRevision]);

  useEffect(() => {
    setLinkPreviewDoc(true);
    if (!previewDocument?.documentId) {
      setRelatedNotes([]);
      return;
    }
    let cancelled = false;
    void api.knowledgeByDocument(previewDocument.documentId)
      .then((res) => { if (!cancelled) setRelatedNotes(res.items || []); })
      .catch(() => { if (!cancelled) setRelatedNotes([]); });
    return () => { cancelled = true; };
  }, [previewDocument?.documentId, notesRevision]);

  const filteredRelated = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    if (!needle) return relatedNotes;
    return relatedNotes.filter((item) =>
      `${item.title} ${item.content}`.toLocaleLowerCase().includes(needle),
    );
  }, [query, relatedNotes]);

  const relatedIds = useMemo(() => new Set(filteredRelated.map((item) => item.id)), [filteredRelated]);

  const filteredRest = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return notes
      .filter((item) => !relatedIds.has(item.id))
      .filter((item) => !needle || `${item.title} ${item.content}`.toLocaleLowerCase().includes(needle))
      .sort((a, b) => {
        if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
        return (b.updated_at || "").localeCompare(a.updated_at || "");
      });
  }, [notes, query, relatedIds]);

  function handleReferenceNote(note: PersonalKnowledgeItem) {
    const current = useChatUiStore.getState().references;
    if (current.some((ref) => ref.type === "note" && ref.id === note.id)) {
      notifyInfo(`已引用笔记「${note.title || "未命名笔记"}」`);
      return;
    }
    if (current.filter((ref) => ref.type === "note").length >= 4) {
      notifyError("每条消息最多引用 4 条笔记。");
      return;
    }
    setReferences((list) => [
      ...list,
      { type: "note" as const, id: note.id, title: note.title || "未命名笔记" },
    ].slice(0, 12));
    notifyInfo(`已将笔记「${note.title || "未命名笔记"}」加入对话引用`);
  }

  async function handleQuickSave() {
    const content = quickContent.trim();
    if (!content || saving) return;
    const derivedTitle = quickTitle.trim()
      || content.split("\n")[0].replace(/^#+\s*/, "").trim().slice(0, 42)
      || "学习速记";
    const references = previewDocument && linkPreviewDoc
      ? [{ document_id: previewDocument.documentId, title: previewDocument.title }]
      : [];
    setSaving(true);
    try {
      const created = await api.createMemoryKnowledge({
        scope: activeLibrary ? "library" : "global",
        kind: "course_insight",
        title: derivedTitle,
        content,
        pinned: false,
        references,
      });
      setQuickTitle("");
      setQuickContent("");
      setNotes((current) => [created.item, ...current]);
      if (references.length > 0) {
        setRelatedNotes((current) => [created.item, ...current]);
      }
      bumpNotesRevision();
      notifyInfo(`已记录笔记「${created.item.title}」`);
    } catch (reason) {
      notifyError(reason instanceof Error ? reason.message : "保存笔记失败，请重试。");
    } finally {
      setSaving(false);
    }
  }

  function renderNoteCard(note: PersonalKnowledgeItem) {
    const active = activeNoteId === note.id;
    const assetCount = note.assets?.length ?? 0;
    return (
      <div key={note.id} className={`workspace-note-row${active ? " active" : ""}`}>
        <button
          type="button"
          className="workspace-note-main"
          onClick={() => onOpenNote(note)}
        >
          <span className="workspace-note-head">
            {note.pinned && <Pin size={12} className="workspace-note-pin" aria-label="置顶" />}
            <strong>{note.title || "未命名笔记"}</strong>
          </span>
          {note.content && <p>{note.content.replace(/\s+/g, " ").slice(0, 88)}</p>}
          <span className="workspace-note-meta">
            <span>{note.scope === "global" ? "全局" : "项目"}</span>
            {assetCount > 0 && (
              <span className="workspace-note-photo">
                <Image size={12} />{assetCount} 张原图
              </span>
            )}
          </span>
        </button>
        <button
          type="button"
          className="library-tree-quick-btn workspace-note-ref"
          aria-label={`在对话中引用笔记 ${note.title || "未命名笔记"}`}
          title="插入 @笔记 引用到对话输入框"
          onClick={() => handleReferenceNote(note)}
        >
          <AtSign size={13} />
        </button>
      </div>
    );
  }

  return (
    <div className="workspace-tab-pane workspace-notes-pane">
      <div className="workspace-toolbar">
        <label className="workspace-search">
          <Search size={13} />
          <input
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索笔记…"
            aria-label="搜索项目笔记"
          />
          {query && (
            <button type="button" className="workspace-search-clear" aria-label="清空搜索" onClick={() => setQuery("")}>
              <X size={12} />
            </button>
          )}
        </label>
        <button
          type="button"
          className="workspace-mini-btn"
          title="打开完整笔记页（支持 Markdown 编辑与手写拍照 OCR）"
          onClick={() => navigate("/notes")}
        >
          <span>管理</span>
          <ExternalLink size={12} />
        </button>
      </div>

      <div className="workspace-scroll">
        {previewDocument && filteredRelated.length > 0 && (
          <section className="workspace-note-group" aria-label="当前资料相关笔记">
            <div className="workspace-group-label">
              <Bookmark size={12} />
              <span>当前资料相关笔记（{filteredRelated.length}）</span>
            </div>
            <div className="workspace-note-list">
              {filteredRelated.map(renderNoteCard)}
            </div>
          </section>
        )}

        <section className="workspace-note-group" aria-label="项目与全局笔记">
          {previewDocument && filteredRelated.length > 0 && filteredRest.length > 0 && (
            <div className="workspace-group-label">
              <span>全部笔记</span>
            </div>
          )}
          {loading && !notes.length ? (
            <div className="workspace-empty"><p>正在读取笔记…</p></div>
          ) : filteredRest.length > 0 ? (
            <div className="workspace-note-list">
              {filteredRest.map(renderNoteCard)}
            </div>
          ) : filteredRelated.length === 0 ? (
            <div className="workspace-empty">
              <p>{query ? "没有找到匹配的笔记。" : "还没有笔记。你可以在下方快速记一条，或在对话回答下点击「记到笔记」。"}</p>
            </div>
          ) : null}
        </section>
      </div>

      <form
        className="workspace-quick-note"
        onSubmit={(event) => {
          event.preventDefault();
          void handleQuickSave();
        }}
      >
        <div className="workspace-quick-note-head">
          <strong>快速记一条</strong>
          {previewDocument && linkPreviewDoc && (
            <span className="workspace-quick-note-link" title={`将自动关联《${previewDocument.title}》`}>
              <span>关联：{previewDocument.title}</span>
              <button
                type="button"
                aria-label="取消自动关联当前资料"
                onClick={() => setLinkPreviewDoc(false)}
              >
                <X size={11} />
              </button>
            </span>
          )}
        </div>
        <input
          type="text"
          value={quickTitle}
          onChange={(event) => setQuickTitle(event.target.value)}
          placeholder="标题（可选，默认取首行）"
          aria-label="速记标题"
        />
        <textarea
          rows={2}
          value={quickContent}
          onChange={(event) => setQuickContent(event.target.value)}
          placeholder="记下公式、直觉理解或疑问…（Ctrl+Enter 保存）"
          aria-label="快速记一条笔记内容"
          onKeyDown={(event) => {
            if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
              event.preventDefault();
              void handleQuickSave();
            }
          }}
        />
        <div className="workspace-quick-note-footer">
          <button
            type="button"
            className="text-link"
            onClick={() => navigate("/notes")}
          >
            手写 OCR / 长文编辑 ↗
          </button>
          <button
            type="submit"
            className="quiet-button"
            disabled={!quickContent.trim() || saving}
          >
            <Plus size={13} />{saving ? "保存中…" : "保存"}
          </button>
        </div>
      </form>
    </div>
  );
}
