/**
 * `/chat` 专属右侧工作台（3 叶：文件 | 笔记 | 本轮依据 + 统一同屏预览）。
 *
 * 响应式契约（见设计方案 §3.4 B）：
 * - >= 1440px 且打开预览且列表未折叠：双栏并排（220px 3 叶列表 + 可拖拽 360-560px 预览），对话区保底 >= 480px；
 * - 1080-1439px 或列表已折叠：单槽原地切换（预览右上/左上带 `← 返回` 切回 3 叶列表），对话区保底 >= 420px；
 * - < 1080px：浮层滑出，Esc 优先关闭预览再关闭浮层。
 */
import { lazy, Suspense, useEffect, type MouseEvent as ReactMouseEvent } from "react";
import { PanelRightClose, PanelRightOpen, X } from "lucide-react";

import { useUiStore, type WorkspacePreview, type WorkspaceTab } from "../../stores/uiStore";
import type { Attribution, DocumentSummary, KnowledgeContext, LibrarySummary, PersonalKnowledgeItem, SourceRef } from "../../types";
import { IconButton, LoadingState } from "../common";
import { ChatWorkspaceEvidenceTab } from "./ChatWorkspaceEvidenceTab";
import { ChatWorkspaceFilesTab } from "./ChatWorkspaceFilesTab";
import { ChatWorkspaceNotesTab } from "./ChatWorkspaceNotesTab";

const ChatWorkspacePreview = lazy(() => import("./ChatWorkspacePreview").then((m) => ({ default: m.ChatWorkspacePreview })));

export interface ContextPanelView {
  contextOpen: boolean;
  desktop: boolean;
  wideDesktop: boolean;
  leftOpen: boolean;
  rightAutoCollapsed: boolean;
  setPreview: (side: "left" | "right", open: boolean) => void;
  setPanelOpen?: (side: "left" | "right", open: boolean) => void;
  setContextOpen: (open: boolean) => void;
  activeLibrary: LibrarySummary | null;
  documents: DocumentSummary[];
  documentImportVersion: number;
  documentImporting: boolean;
  selectedDocumentIds: string[];
  toggleDocumentScope: (documentId: string) => void;
  setDocumentScope: (documentIds: string[]) => void;
  clearDocumentScope: () => void;
  startDocumentImport: () => void;
  importDroppedFiles: (files: File[]) => void;
  reloadScopedData: () => Promise<void>;
  knowledgeContext: KnowledgeContext | null;
  sourceContext: Attribution | null;
  openMapForConcept: (conceptId: string) => void;
}

export function ContextPanel({ view }: { view: ContextPanelView }) {
  const {
    contextOpen,
    desktop,
    wideDesktop,
    leftOpen,
    rightAutoCollapsed,
    setPreview,
    setPanelOpen,
    setContextOpen,
    activeLibrary,
    documents,
    documentImportVersion,
    documentImporting,
    selectedDocumentIds,
    toggleDocumentScope,
    setDocumentScope,
    clearDocumentScope,
    startDocumentImport,
    importDroppedFiles,
    reloadScopedData,
    knowledgeContext,
    sourceContext,
    openMapForConcept,
  } = view;

  const workspaceTab = useUiStore((state) => state.workspaceTab);
  const setWorkspaceTab = useUiStore((state) => state.setWorkspaceTab);
  const workspacePreview = useUiStore((state) => state.workspacePreview);
  const setWorkspacePreview = useUiStore((state) => state.setWorkspacePreview);
  const listCollapsed = useUiStore((state) => state.workspaceListCollapsed);
  const setListCollapsed = useUiStore((state) => state.setWorkspaceListCollapsed);
  const previewWidth = useUiStore((state) => state.workspacePreviewWidth);
  const setPreviewWidth = useUiStore((state) => state.setWorkspacePreviewWidth);

  const hasPreview = workspacePreview !== null;
  const isDualPane = wideDesktop && hasPreview && !listCollapsed;

  // Esc 优先关闭同屏预览（单槽/双栏一致）
  useEffect(() => {
    if (!hasPreview) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setWorkspacePreview(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [hasPreview, setWorkspacePreview]);

  function closePanel() {
    if (!desktop) {
      setContextOpen(false);
    } else if (rightAutoCollapsed) {
      setPreview("right", false);
    } else {
      setPanelOpen?.("right", false);
    }
  }

  function openDocumentById(documentId: string, title?: string, chunkId?: string | null) {
    const doc = documents.find((item) => item.document_id === documentId);
    setWorkspacePreview({
      kind: "document",
      documentId,
      title: title || doc?.title || doc?.source || "资料预览",
      collection: doc?.collection === "wiki" ? "wiki" : "material",
      chunkId: chunkId || null,
    });
  }

  function openSourcePreview(source: SourceRef) {
    if (!source.document_id) return;
    setWorkspacePreview({
      kind: "document",
      documentId: source.document_id,
      title: source.title || "引用原文",
      chunkId: source.chunk_id || null,
      collection: source.collection === "wiki" ? "wiki" : "material",
      heading: source.heading || null,
      page: source.page || null,
      slide: source.slide || null,
    });
  }

  function openNotePreview(note: PersonalKnowledgeItem) {
    setWorkspacePreview({
      kind: "note",
      noteId: note.id,
      note,
    });
  }

  function openConceptPreview(conceptId: string) {
    setWorkspacePreview({
      kind: "concept",
      conceptId,
    });
  }

  function startResize(event: ReactMouseEvent<HTMLDivElement>) {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = previewWidth;
    const leftUsed = leftOpen ? 252 : 0;
    const listUsed = isDualPane ? 220 : 0;
    const chatFloor = isDualPane ? 480 : 420;
    const maxAllowed = Math.max(360, Math.min(560, window.innerWidth - leftUsed - listUsed - chatFloor));

    const onMove = (moveEvent: MouseEvent) => {
      const next = Math.max(360, Math.min(maxAllowed, startWidth + (startX - moveEvent.clientX)));
      setPreviewWidth(next);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  }

  const evidenceCount = (sourceContext?.sources?.length || 0)
    + (knowledgeContext?.concepts?.length ? (sourceContext?.sources?.length ? 0 : knowledgeContext.concepts.length) : 0);

  const activeDocumentPreview = workspacePreview?.kind === "document"
    ? { documentId: workspacePreview.documentId, title: workspacePreview.title }
    : null;
  const activeNoteId = workspacePreview?.kind === "note" ? workspacePreview.noteId : null;

  const tabsHeader = (
    <div className="context-tabs" role="tablist" aria-label="项目工作台视图">
      {(
        [
          { id: "files" as WorkspaceTab, label: "文件" },
          { id: "notes" as WorkspaceTab, label: "笔记" },
          { id: "evidence" as WorkspaceTab, label: "本轮依据", badge: evidenceCount },
        ]
      ).map((item) => (
        <button
          key={item.id}
          type="button"
          className={workspaceTab === item.id ? "active" : ""}
          role="tab"
          aria-selected={workspaceTab === item.id}
          onClick={() => setWorkspaceTab(item.id)}
        >
          <span>{item.label}</span>
          {item.badge ? <em className="workspace-tab-badge">{item.badge}</em> : null}
        </button>
      ))}
    </div>
  );

  const listColumn = (
    <div className={`workspace-list-col${isDualPane ? " is-dual" : ""}`}>
      <div className="context-header">
        <strong>项目工作台</strong>
        <div className="workspace-header-actions">
          {isDualPane && (
            <IconButton
              label="收起侧栏列表，专注预览"
              title="收起列表，留出更多阅读空间"
              onClick={() => setListCollapsed(true)}
            >
              <PanelRightClose size={16} />
            </IconButton>
          )}
          {!isDualPane && (
            <IconButton label="关闭项目工作台" onClick={closePanel}>
              <X size={18} strokeWidth={1.5} />
            </IconButton>
          )}
        </div>
      </div>
      {tabsHeader}
      {workspaceTab === "files" ? (
        <ChatWorkspaceFilesTab
          activeLibrary={activeLibrary}
          documentImportVersion={documentImportVersion}
          documentImporting={documentImporting}
          selectedDocumentIds={selectedDocumentIds}
          activeDocumentId={activeDocumentPreview?.documentId ?? null}
          revealDocumentId={activeDocumentPreview?.documentId ?? null}
          onToggleDocumentScope={toggleDocumentScope}
          onSetDocumentScope={setDocumentScope}
          onClearDocumentScope={clearDocumentScope}
          onOpenDocument={openDocumentById}
          onStartImport={startDocumentImport}
          onDropFiles={importDroppedFiles}
          onReloadScopedData={reloadScopedData}
        />
      ) : workspaceTab === "notes" ? (
        <ChatWorkspaceNotesTab
          activeLibrary={activeLibrary}
          activeNoteId={activeNoteId}
          previewDocument={activeDocumentPreview}
          onOpenNote={openNotePreview}
        />
      ) : (
        <ChatWorkspaceEvidenceTab
          sourceContext={sourceContext}
          knowledgeContext={knowledgeContext}
          onOpenSource={openSourcePreview}
          onOpenConcept={openConceptPreview}
          onOpenMap={openMapForConcept}
        />
      )}
    </div>
  );

  function handlePreviewBack() {
    if (wideDesktop && listCollapsed) {
      setListCollapsed(false);
    } else {
      setWorkspacePreview(null);
    }
  }

  return (
    <aside
      className={`context-panel${contextOpen ? " open" : ""}${hasPreview ? " has-preview" : ""}${isDualPane ? " is-dual" : ""}`}
      aria-label="项目工作台"
    >
      {desktop && hasPreview && !rightAutoCollapsed && (
        <div
          className="workspace-resizer"
          role="separator"
          aria-orientation="vertical"
          aria-label="拖拽调整工作台预览宽度"
          onMouseDown={startResize}
        />
      )}
      <div className="workspace-body">
        {(!hasPreview || isDualPane) && listColumn}
        {hasPreview && workspacePreview && (
          <div className="workspace-preview-slot">
            {wideDesktop && listCollapsed && (
              <button
                type="button"
                className="workspace-expand-list-btn"
                title="展开 3 叶工作台列表"
                aria-label="展开工作台列表"
                onClick={() => setListCollapsed(false)}
              >
                <PanelRightOpen size={14} />
              </button>
            )}
            <Suspense fallback={<LoadingState label="正在打开预览…" />}>
              <ChatWorkspacePreview
                preview={workspacePreview as WorkspacePreview}
                documents={documents}
                showBackButton={!isDualPane}
                backLabel={wideDesktop && listCollapsed ? "展开列表" : "返回"}
                onBack={handlePreviewBack}
                onClose={() => setWorkspacePreview(null)}
                onOpenDocument={openDocumentById}
                onOpenConcept={openConceptPreview}
                onOpenMap={openMapForConcept}
              />
            </Suspense>
          </div>
        )}
      </div>
    </aside>
  );
}
