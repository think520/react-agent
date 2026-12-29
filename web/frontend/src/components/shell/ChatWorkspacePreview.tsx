import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { ArrowLeft, AtSign, ExternalLink, FileText, Image, Map as MapIcon, X } from "lucide-react";
import ReactMarkdown from "react-markdown";
import { useLocation, useNavigate } from "react-router-dom";

import { api } from "../../lib/api";
import { readerLocation } from "../../lib/documentLinks";
import { SAFE_MARKDOWN_COMPONENTS } from "../../lib/markdownLinks";
import { MARKDOWN_REHYPE_PLUGINS, MARKDOWN_REMARK_PLUGINS, normalizeMathDelimiters } from "../../lib/markdownMath";
import { setReferences, useChatUiStore } from "../../stores/chatStore";
import { notifyError, notifyInfo } from "../../stores/noticeStore";
import { useUiStore, type WorkspacePreview } from "../../stores/uiStore";
import type { DocumentSummary, PersonalKnowledgeItem } from "../../types";
import { IconButton, LoadingState } from "../common";
import { ConceptSidebar } from "../ConceptSidebar";

const LazyDocumentReader = lazy(() =>
  import("../DocumentReader").then((module) => ({ default: module.DocumentReader })),
);

export interface ChatWorkspacePreviewProps {
  preview: WorkspacePreview;
  documents: DocumentSummary[];
  showBackButton: boolean;
  backLabel?: string;
  onBack: () => void;
  onClose: () => void;
  onOpenDocument: (documentId: string, title?: string, chunkId?: string | null) => void;
  onOpenConcept: (conceptId: string) => void;
  onOpenMap: (conceptId: string) => void;
}

export function ChatWorkspacePreview({
  preview,
  documents,
  showBackButton,
  backLabel = "返回列表",
  onBack,
  onClose,
  onOpenDocument,
  onOpenConcept,
  onOpenMap,
}: ChatWorkspacePreviewProps) {
  const location = useLocation();
  const navigate = useNavigate();
  const previewScrollRef = useRef<HTMLDivElement>(null);
  const lastChatSessionTitle = useUiStore((state) => state.lastChatSessionTitle);

  if (preview.kind === "concept") {
    return (
      <div className="workspace-preview-pane" aria-label="概念详情预览">
        <header className="workspace-preview-header">
          <div className="workspace-preview-title-wrap">
            {showBackButton && (
              <button type="button" className="workspace-back-btn" onClick={onBack}>
                <ArrowLeft size={14} /><span>{backLabel}</span>
              </button>
            )}
            <div className="workspace-preview-heading">
              <span>概念详情</span>
              <h3>知识地图节点</h3>
            </div>
          </div>
          <div className="workspace-preview-actions">
            <button
              type="button"
              className="workspace-mini-btn"
              onClick={() => onOpenMap(preview.conceptId)}
              title="在知识地图中定位此概念"
            >
              <MapIcon size={13} /><span>地图</span>
            </button>
            <IconButton label="关闭预览" onClick={onClose}><X size={16} /></IconButton>
          </div>
        </header>
        <div className="workspace-preview-scroll workspace-preview-concept-wrap">
          <ConceptSidebar
            embedded
            conceptId={preview.conceptId}
            onClose={onClose}
            onNavigateConcept={onOpenConcept}
            onConceptUpdated={() => useUiStore.getState().bumpGraphRevision()}
          />
        </div>
      </div>
    );
  }

  if (preview.kind === "note") {
    return (
      <NoteInlinePreview
        noteId={preview.noteId}
        initialNote={preview.note || null}
        showBackButton={showBackButton}
        backLabel={backLabel}
        onBack={onBack}
        onClose={onClose}
        onOpenDocument={onOpenDocument}
        onOpenNotesPage={() => navigate("/notes")}
      />
    );
  }

  const matchedDoc = documents.find((item) => item.document_id === preview.documentId);
  const docSummary: DocumentSummary = matchedDoc || {
    document_id: preview.documentId,
    source: preview.title || preview.documentId,
    title: preview.title || "资料预览",
    kind: "document",
    collection: preview.collection === "wiki" ? "wiki" : "material",
    content_role: "content",
  };
  const fullPath = readerLocation({
    document_id: preview.documentId,
    chunk_id: preview.chunkId || undefined,
    collection: preview.collection || docSummary.collection,
  });
  const subLabel = preview.heading
    || (preview.page ? `第 ${preview.page} 页` : preview.slide ? `第 ${preview.slide} 页` : "");

  return (
    <div className="workspace-preview-pane" aria-label="资料原文同屏预览">
      <header className="workspace-preview-header">
        <div className="workspace-preview-title-wrap">
          {showBackButton && (
            <button type="button" className="workspace-back-btn" onClick={onBack}>
              <ArrowLeft size={14} /><span>{backLabel}</span>
            </button>
          )}
          <div className="workspace-preview-heading">
            <span>{preview.chunkId ? "引用原文对照" : "资料预览"}</span>
            <h3 title={docSummary.title || preview.title}>{docSummary.title || preview.title}</h3>
            {subLabel && <small>{subLabel}</small>}
          </div>
        </div>
        <div className="workspace-preview-actions">
          {fullPath && (
            <button
              type="button"
              className="workspace-mini-btn"
              title="在完整阅读页中打开"
              onClick={() => navigate(fullPath, {
                state: location.pathname.startsWith("/chat")
                  ? {
                      returnTo: location.pathname + location.search,
                      returnLabel: lastChatSessionTitle ? `返回对话 · ${lastChatSessionTitle}` : "返回刚才的对话",
                    }
                  : undefined,
              })}
            >
              <span>全屏打开</span>
              <ExternalLink size={12} />
            </button>
          )}
          <IconButton label="关闭原文预览" onClick={onClose}><X size={16} /></IconButton>
        </div>
      </header>
      <div className="workspace-preview-scroll" ref={previewScrollRef}>
        <Suspense fallback={<LoadingState label="正在加载原文…" />}>
          <LazyDocumentReader
            key={`${preview.documentId}:${preview.chunkId || ""}`}
            documentId={preview.documentId}
            collection={preview.collection === "wiki" ? "wiki" : "material"}
            chunkId={preview.chunkId || null}
            documentSummary={docSummary}
            scrollRef={previewScrollRef}
            onError={(msg) => notifyError(msg)}
          />
        </Suspense>
      </div>
    </div>
  );
}

function NoteInlinePreview({
  noteId,
  initialNote,
  showBackButton,
  backLabel,
  onBack,
  onClose,
  onOpenDocument,
  onOpenNotesPage,
}: {
  noteId: string;
  initialNote: PersonalKnowledgeItem | null;
  showBackButton: boolean;
  backLabel: string;
  onBack: () => void;
  onClose: () => void;
  onOpenDocument: (documentId: string, title?: string, chunkId?: string | null) => void;
  onOpenNotesPage: () => void;
}) {
  const [note, setNote] = useState<PersonalKnowledgeItem | null>(initialNote);
  const [loading, setLoading] = useState(!initialNote);
  const [activeAssetId, setActiveAssetId] = useState<string | null>(null);

  useEffect(() => {
    setActiveAssetId(null);
    if (initialNote && initialNote.id === noteId) {
      setNote(initialNote);
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    void api.memoryKnowledge("all", "")
      .then((res) => {
        if (cancelled) return;
        const found = (res.items || []).find((item) => item.id === noteId) || null;
        setNote(found);
      })
      .catch(() => { if (!cancelled) setNote(null); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [initialNote, noteId]);

  function referenceCurrentNote() {
    if (!note) return;
    const current = useChatUiStore.getState().references;
    if (current.some((ref) => ref.type === "note" && ref.id === note.id)) {
      notifyInfo(`已引用笔记「${note.title}」`);
      return;
    }
    if (current.filter((ref) => ref.type === "note").length >= 4) {
      notifyError("每条消息最多引用 4 条笔记。");
      return;
    }
    setReferences((list) => [...list, { type: "note" as const, id: note.id, title: note.title || "未命名笔记" }].slice(0, 12));
    notifyInfo(`已将笔记「${note.title}」加入对话引用`);
  }

  const assets = note?.assets || [];
  const activeAsset = assets.find((item) => item.asset_id === activeAssetId) || null;

  return (
    <div className="workspace-preview-pane" aria-label="笔记同屏预览">
      <header className="workspace-preview-header">
        <div className="workspace-preview-title-wrap">
          {showBackButton && (
            <button type="button" className="workspace-back-btn" onClick={onBack}>
              <ArrowLeft size={14} /><span>{backLabel}</span>
            </button>
          )}
          <div className="workspace-preview-heading">
            <span>{note?.scope === "global" ? "全局笔记" : "项目笔记"}</span>
            <h3 title={note?.title || "笔记预览"}>{note?.title || "笔记预览"}</h3>
          </div>
        </div>
        <div className="workspace-preview-actions">
          {note && (
            <button
              type="button"
              className="workspace-mini-btn"
              title="将这篇笔记作为 @ 引用插入对话"
              onClick={referenceCurrentNote}
            >
              <AtSign size={12} /><span>引用</span>
            </button>
          )}
          <button
            type="button"
            className="workspace-mini-btn"
            title="前往笔记页编辑或手写校对"
            onClick={onOpenNotesPage}
          >
            <span>编辑</span>
            <ExternalLink size={12} />
          </button>
          <IconButton label="关闭笔记预览" onClick={onClose}><X size={16} /></IconButton>
        </div>
      </header>
      <div className="workspace-preview-scroll">
        {loading ? (
          <LoadingState label="正在读取笔记…" />
        ) : !note ? (
          <div className="workspace-empty"><p>找不到这篇笔记，可能已被删除。</p></div>
        ) : (
          <article className="workspace-note-preview">
            {assets.length > 0 && (
              <div className="workspace-note-assets">
                <div className="workspace-note-assets-head">
                  <Image size={13} /><span>手写原图（{assets.length} 张）</span>
                </div>
                <div className="workspace-note-assets-grid">
                  {assets.map((asset) => {
                    const url = api.noteAssetUrl(asset.asset_id, note.scope);
                    const selected = activeAssetId === asset.asset_id;
                    return (
                      <button
                        key={asset.asset_id}
                        type="button"
                        className={`workspace-note-asset-thumb${selected ? " active" : ""}`}
                        onClick={() => setActiveAssetId(selected ? null : asset.asset_id)}
                      >
                        <img src={url} alt={asset.filename || "手写原图"} />
                      </button>
                    );
                  })}
                </div>
                {activeAsset && (
                  <div className="workspace-note-asset-zoom">
                    <img
                      src={api.noteAssetUrl(activeAsset.asset_id, note.scope)}
                      alt={activeAsset.filename || "手写原图大图"}
                    />
                  </div>
                )}
              </div>
            )}

            <div className="answer-prose workspace-note-prose">
              <ReactMarkdown
                remarkPlugins={MARKDOWN_REMARK_PLUGINS}
                rehypePlugins={MARKDOWN_REHYPE_PLUGINS}
                components={SAFE_MARKDOWN_COMPONENTS}
              >
                {normalizeMathDelimiters(note.content || "")}
              </ReactMarkdown>
            </div>

            {note.references && note.references.length > 0 && (
              <div className="workspace-note-refs">
                <span>关联资料</span>
                <div>
                  {note.references.map((ref, idx) => (
                    <button
                      key={`${ref.document_id}:${idx}`}
                      type="button"
                      className="workspace-note-ref-chip"
                      onClick={() => onOpenDocument(ref.document_id, ref.title, ref.chunk_id || null)}
                    >
                      <FileText size={12} />
                      <span>{ref.title || ref.document_id}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </article>
        )}
      </div>
    </div>
  );
}
