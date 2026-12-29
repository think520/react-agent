/** LibraryPage 阅读区：标签条与 DocumentReader 主列。 */
import type { Dispatch, SetStateAction } from "react";
import { CheckCircle2, MessageCircle, MoreHorizontal, Pencil, RefreshCw, Sparkles } from "lucide-react";
import type { NavigateFunction } from "react-router-dom";

import { DocumentReader } from "../../components/DocumentReader";
import { MathText } from "../../components/MathText";
import { ScrollIndicator } from "../../components/ScrollIndicator";
import { EmptyState } from "../../components/common";
import { isEditableDocument } from "../../lib/documentLinks";
import type { DocumentExtractionStatus, DocumentSection, DocumentSummary } from "../../types";
import type { createLibraryMaterialActions } from "./libraryActions";

type MaterialActions = ReturnType<typeof createLibraryMaterialActions>;

const DOCUMENT_KIND_LABELS: Record<string, string> = {
  course_document: "课程资料",
  course_note: "课程笔记",
  markdown: "Markdown 文档",
  pdf: "PDF 文档",
  docx: "Word 文档",
  pptx: "PPT 课件",
  txt: "文本文档",
  web_snapshot: "网页快照",
};

function localizeDocumentKind(kind?: string): string {
  if (!kind) return "本地资料";
  return DOCUMENT_KIND_LABELS[kind] || DOCUMENT_KIND_LABELS[kind.toLowerCase()] || kind;
}

function isFakeTruncatedSummary(summary: string | undefined, sections: DocumentSection[]): boolean {
  const trimmed = (summary || "").replace(/…$|\.{3}$/, "").trim();
  if (!trimmed || trimmed.length < 16 || !sections.length) return false;
  const firstBody = (sections[0].text || "").replace(/\s+/g, " ").trim();
  const normSummary = trimmed.replace(/\s+/g, " ");
  return firstBody.startsWith(normSummary.slice(0, Math.min(normSummary.length, 40)));
}

export interface LibraryReadingAreaProps {
  retryFailedSections: MaterialActions["retryFailedSections"];
  searchParams: URLSearchParams;
  setError: (value: string) => void;
  setSections: (value: DocumentSection[]) => void;
  onDocumentUpdated?: (document: DocumentSummary) => void;
  readerReloadToken: number;
  askAboutDocument: MaterialActions["askAboutDocument"];
  setEditingDocumentId: Dispatch<SetStateAction<string | null>>;
  closeTab: (tabId: string) => void;
  openIds: string[];
  documents: DocumentSummary[];
  effectiveExtractionStatus: MaterialActions["effectiveExtractionStatus"];
  extractAndReview: MaterialActions["extractAndReview"];
  extractionStatuses: Record<string, DocumentExtractionStatus>;
  navigate: NavigateFunction;
  openExtractionReview: MaterialActions["openExtractionReview"];
  readerScrollRef: { current: HTMLElement | null };
  sections: DocumentSection[];
  selectDocument: MaterialActions["selectDocument"];
  selected: DocumentSummary | undefined;
  selectedId: string | null;
  setSelectedId: Dispatch<SetStateAction<string | null>>;
  startingExtractionId: string | null;
  tabsReady?: boolean;
}

export function LibraryReadingArea(props: LibraryReadingAreaProps) {
  const {
    closeTab,
    openIds,
    documents,
    effectiveExtractionStatus,
    extractAndReview,
    extractionStatuses,
    navigate,
    openExtractionReview,
    readerScrollRef,
    sections,
    selectDocument,
    selected,
    selectedId,
    setSelectedId,
    startingExtractionId,
    askAboutDocument,
    setEditingDocumentId,
    retryFailedSections,
    searchParams,
    setError,
    setSections,
    onDocumentUpdated,
    readerReloadToken,
    tabsReady = true,
  } = props;

  const tabTitle = (tabId: string) => {
    const document = documents.find((item) => item.document_id === tabId);
    return document?.title || document?.source || (tabsReady ? "未命名的资料" : "正在读取资料…");
  };

  return (
    <>
      {!(selected || openIds.length > 0) && (
        <div className="library-reader-placeholder">
          <EmptyState
            state="reading"
            title="从左边选一份资料开始阅读"
            description="文件夹树里点一份资料，它会在这一栏打开；打开过的资料会留在标签条里。"
          />
        </div>
      )}
      {(selected || openIds.length > 0) && (
        <div className="library-reader-wrap">
          <ScrollIndicator targetRef={readerScrollRef} />
          <div className="library-reader-column" ref={(node) => { readerScrollRef.current = node; }}>
            {openIds.length > 0 && (
              <div className="reader-tabs" role="tablist" aria-label="打开的资料">
                {openIds.map((tabId) => (
                  <span key={tabId} className={selectedId === tabId ? "reader-tab active" : "reader-tab"}>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={selectedId === tabId}
                      onClick={() => {
                        selectDocument(tabId);
                      }}
                    >
                      {tabTitle(tabId)}
                    </button>
                    <button
                      type="button"
                      className="reader-tab-close"
                      aria-label={`关闭 ${tabTitle(tabId)}`}
                      onClick={() => {
                        const wasActive = selectedId === tabId;
                        closeTab(tabId);
                        if (wasActive) {
                          const remaining = openIds.filter((item) => item !== tabId);
                          const index = openIds.indexOf(tabId);
                          const next = remaining[index] ?? remaining[index - 1];
                          if (next) selectDocument(next);
                          else setSelectedId(null);
                        }
                      }}
                    >
                      ×
                    </button>
                  </span>
                ))}
              </div>
            )}
            <article className="document-reader">
              {tabsReady && selectedId && !selected && (
                <EmptyState
                  state="reading"
                  title="这份资料已不可用"
                  description="它可能已被移动、归档或删除。请从左侧重新选择一份资料，或关闭这个标签。"
                />
              )}
              {selected && (
                <header>
                  <span>{localizeDocumentKind(selected.kind)}{selected.course ? ` · ${selected.course}` : ""}</span>
                  <h2>{selected.title || selected.source}</h2>
                  <div className="reader-actions">
                    {effectiveExtractionStatus(selected) === "not_started" && (
                      <button className="primary-button reader-extract" disabled={startingExtractionId === selected.document_id || !sections.length} onClick={() => void extractAndReview(selected)}>
                        <Sparkles size={15} />{startingExtractionId === selected.document_id ? "正在启动…" : "提取概念"}
                      </button>
                    )}
                    {effectiveExtractionStatus(selected) === "extracting" && (
                      <button className="quiet-button reader-extract status-extracting" onClick={() => openExtractionReview(selected, extractionStatuses[selected.document_id]!)}>
                        <RefreshCw size={15} />正在提取 · 查看进度
                      </button>
                    )}
                    {effectiveExtractionStatus(selected) === "review" && (
                      <button className="primary-button reader-extract" onClick={() => openExtractionReview(selected, extractionStatuses[selected.document_id]!)}>
                        <Sparkles size={15} />审查概念 · {extractionStatuses[selected.document_id]?.pending_count || 0}
                      </button>
                    )}
                    {effectiveExtractionStatus(selected) === "completed" && (
                      <button className="quiet-button reader-extract status-completed" onClick={() => navigate("/knowledge-map")}>
                        <CheckCircle2 size={15} />已提取 · 查看图谱
                      </button>
                    )}
                    {(effectiveExtractionStatus(selected) === "failed" || effectiveExtractionStatus(selected) === "stale") && (
                      <button className="primary-button reader-extract" disabled={startingExtractionId === selected.document_id || !sections.length} onClick={() => void extractAndReview(selected, true)}>
                        <RefreshCw size={15} />{effectiveExtractionStatus(selected) === "failed" ? "重新尝试" : "重新提取"}
                      </button>
                    )}
                    <button className="quiet-button" onClick={askAboutDocument}><MessageCircle size={15} />基于此文档提问</button>
                    {isEditableDocument(selected) && (
                      <button className="quiet-button" onClick={() => setEditingDocumentId(selected.document_id)}><Pencil size={15} />编辑</button>
                    )}
                    {["review", "completed"].includes(effectiveExtractionStatus(selected)) && (
                      <details className="reader-extract-more">
                        <summary className="icon-button" aria-label="更多概念操作" title="更多概念操作"><MoreHorizontal size={16} /></summary>
                        <div>
                          {!!extractionStatuses[selected.document_id]?.run.failed_sections?.length && (
                            <button onClick={() => void retryFailedSections(selected)}><RefreshCw size={14} />只重试失败章节</button>
                          )}
                          <button onClick={() => void extractAndReview(selected, true)}><RefreshCw size={14} />重新提取</button>
                        </div>
                      </details>
                    )}
                  </div>
                  {selected.summary && !isFakeTruncatedSummary(selected.summary, sections) && (
                    <p><MathText text={selected.summary} /></p>
                  )}
                </header>
              )}
              {selected && (
                <DocumentReader
                  key={selected.document_id}
                  documentId={selected.document_id}
                  collection="material"
                  chunkId={searchParams.get("chunk")}
                  documentSummary={selected}
                  scrollRef={readerScrollRef}
                  onError={setError}
                  onSectionsLoaded={setSections}
                  onDocumentUpdated={onDocumentUpdated}
                  reloadToken={readerReloadToken}
                />
              )}
            </article>
          </div>
        </div>
      )}
    </>
  );
}
