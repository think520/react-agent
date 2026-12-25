/**
 * ReaderPage — /library/read/:id (TASKS_LIBRARY_REWORK task 1).
 *
 * ④ 两套阅读实现合一的第 2 步：这里只剩薄壳——解析路由参数与 search params、
 * 加载资料列表（顶栏标题、上一份/下一份、标签条要用）、渲染顶栏与标签条；
 * 文章主体整体交给 components/DocumentReader。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, CheckCircle2, MessageCircle, Pencil, RefreshCw, Sparkles } from "lucide-react";
import { useLocation, useNavigate, useOutletContext, useParams, useSearchParams } from "react-router-dom";

import type { AppOutletContext } from "../components/AppShell";
import { EmptyState, ErrorNotice, LoadingState } from "../components/common";
import { DocumentEditor } from "../components/DocumentEditor";
import { DocumentReader } from "../components/DocumentReader";
import { NavLibraryIcon } from "../components/icons/BobodanIcons";
import { ApiError, api } from "../lib/api";
import { documentKindLabel } from "../lib/documentLinks";
import { shouldIgnoreShortcut } from "../lib/ime";
import { useReaderTabsStore } from "../stores/readerTabsStore";
import { useUiStore } from "../stores/uiStore";
import { useConfirm } from "../ui/Modal";
import type { DocumentExtractionStatus, DocumentSection, DocumentSummary } from "../types";

type ReaderLocationState = {
  returnTo?: string;
  returnLabel?: string;
} | null;

const EDITABLE_KINDS = new Set(["md", "txt", "markdown", "course_document", "obsidian_note"]);



export function ReaderPage() {
  const { id } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const collection = searchParams.get("collection") === "wiki" ? "wiki" : "material";
  const chunkParam = searchParams.get("chunk");
  const { activeLibrary } = useOutletContext<AppOutletContext>();
  const lastChatSessionId = useUiStore((state) => state.lastChatSessionId);
  const lastChatSessionTitle = useUiStore((state) => state.lastChatSessionTitle);
  const navState = (location.state as ReaderLocationState) || null;
  const returnTo = navState?.returnTo || (chunkParam && lastChatSessionId ? `/chat/${encodeURIComponent(lastChatSessionId)}` : "");
  const returnLabel = navState?.returnLabel || (lastChatSessionTitle ? `返回对话 · ${lastChatSessionTitle}` : "返回刚才的对话");

  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  // 阅读区（DocumentReader）加载完小节后回传的副本：顶栏的「提取概念」按它判断
  // 按钮可用与正文内容，读取语义与搬之前一致。
  const [sections, setSections] = useState<DocumentSection[]>([]);
  const [reloadToken, setReloadToken] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const { confirm, confirmElement } = useConfirm();
  const [editingDocumentId, setEditingDocumentId] = useState<string | null>(null);
  const [startingExtractionId, setStartingExtractionId] = useState<string | null>(null);
  const [extractionStatuses, setExtractionStatuses] = useState<Record<string, DocumentExtractionStatus>>({});
  const pageRef = useRef<HTMLElement>(null);

  const selectedId = id ?? null;
  const selected = documents.find((document) => document.document_id === selectedId) ?? null;
  const selectedIndex = documents.findIndex((document) => document.document_id === selectedId);
  const openTab = useReaderTabsStore((state) => state.open);
  const closeTab = useReaderTabsStore((state) => state.close);
  const openIds = useReaderTabsStore((state) => state.openIds);
  const scrolls = useReaderTabsStore((state) => state.scrolls);

  const loadDocuments = useCallback(async () => {
    if (!activeLibrary) { setDocuments([]); setLoading(false); return; }
    setLoading(true);
    setError("");
    try {
      setDocuments(await api.documents(collection));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法读取资料库。");
    } finally {
      setLoading(false);
    }
  }, [activeLibrary, collection]);

  useEffect(() => { void loadDocuments(); }, [loadDocuments]);

  // Multi-doc tabs: open the current doc and restore its scroll position.
  useEffect(() => {
    if (!selectedId) return;
    openTab(selectedId);
    if (pageRef.current) pageRef.current.scrollTop = scrolls[selectedId] || 0;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  useEffect(() => {
    if (!activeLibrary || collection !== "material") { setExtractionStatuses({}); return; }
    let cancelled = false;
    let timer: number | undefined;
    async function refresh() {
      try {
        const result = await api.graphExtractionStatuses();
        if (cancelled) return;
        setExtractionStatuses(result.documents);
        if (Object.values(result.documents).some((item) => item.status === "extracting")) {
          timer = window.setTimeout(refresh, 1500);
        }
      } catch { /* non-blocking */ }
    }
    void refresh();
    return () => { cancelled = true; if (timer) window.clearTimeout(timer); };
  }, [activeLibrary, collection]);

  function goTo(delta: number) {
    if (!documents.length) return;
    const next = (selectedIndex + delta + documents.length) % documents.length;
    const target = documents[next];
    if (target) navigate("/library/read/" + target.document_id + "?collection=" + collection);
  }

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (!e.defaultPrevented && !shouldIgnoreShortcut(e)) navigate(returnTo || ("/library?collection=" + collection));
        return;
      }
      if (shouldIgnoreShortcut(e)) return;
      if (e.shiftKey && (e.key === "J" || e.key === "j")) goTo(1);
      if (e.shiftKey && (e.key === "K" || e.key === "k")) goTo(-1);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedIndex, documents.length, collection, returnTo]);

  function documentContentVersion(doc: DocumentSummary) {
    return doc.content_hash || [doc.updated_at || "", doc.chunk_count || 0].join(":");
  }

  function effectiveExtractionStatus(document: DocumentSummary) {
    const status = extractionStatuses[document.document_id];
    const currentVersion = documentContentVersion(document);
    const extractedVersion = status?.run.content_version || "";
    if (status && (status.status === "completed" || status.status === "review") && extractedVersion && currentVersion && extractedVersion !== currentVersion) {
      return "stale" as const;
    }
    return status ? status.status : "not_started" as const;
  }

  function openExtractionReview(doc: DocumentSummary, status: DocumentExtractionStatus) {
    navigate("/knowledge-map", { state: { extractionRunId: status.run.run_id, extractingDocumentId: doc.document_id, extractingDocumentTitle: doc.title || doc.source } });
  }

  async function extractAndReview(doc: DocumentSummary, force = false) {
    if (startingExtractionId || !sections.length) return;
    const existing = extractionStatuses[doc.document_id];
    if (!force && existing && existing.status !== "failed") { openExtractionReview(doc, existing); return; }
    if (force && !(await confirm({ title: `重新提取「${doc.title || doc.source}」的概念？`, detail: "这会再次调用模型并消耗 Token。", confirmLabel: "重新提取" }))) return;
    setStartingExtractionId(doc.document_id);
    setError("");
    const content = sections.map((s) => s.text).join("\n\n");
    try {
      const request = { document_id: doc.document_id, document_title: doc.title || doc.source, content, sections, content_version: documentContentVersion(doc), force };
      let extractionRunId: string | undefined;
      try {
        const { run } = await api.graphStartExtraction(request);
        extractionRunId = run.run_id;
        setExtractionStatuses((current) => ({ ...current, [doc.document_id]: { status: run.status === "failed" ? "failed" : run.status === "completed" || run.status === "completed_with_warnings" ? "review" : "extracting", pending_count: 0, run } }));
      } catch (reason) {
        if (!(reason instanceof ApiError) || reason.status !== 404) throw reason;
        await api.graphExtract(request);
      }
      navigate("/knowledge-map", { state: { extractionRunId, extractingDocumentId: doc.document_id, extractingDocumentTitle: doc.title || doc.source } });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法启动概念提取。");
    } finally {
      setStartingExtractionId(null);
    }
  }

  if (!activeLibrary) {
    return <EmptyState state="reading" title="尚未选择资料库" description="先创建或打开一个资料库。" />;
  }

  const editAction = selected && EDITABLE_KINDS.has(selected.kind) ? (
    <button className="quiet-button" onClick={() => setEditingDocumentId(selected.document_id)}><Pencil size={15} />编辑</button>
  ) : null;

  return (
    <section className="page-scroll reader-page" ref={pageRef}>
      {confirmElement}
      <div className="page-container reader-container">
        <header className="reader-topbar">
          {returnTo ? (
            <button className="quiet-button reader-return-chat" title={`${returnLabel}（Esc）`} onClick={() => navigate(returnTo)}>
              <MessageCircle size={15} /><span>{returnLabel}</span>
            </button>
          ) : (
            <button className="quiet-button" title="Esc 返回列表" onClick={() => navigate("/library?collection=" + collection)}><ArrowLeft size={15} />返回资料库</button>
          )}
          {returnTo && (
            <button className="icon-button" aria-label="前往资料库" title="前往资料库" onClick={() => navigate("/library?collection=" + collection)}><NavLibraryIcon size={16} /></button>
          )}
          <div className="reader-topbar-nav">
            <button className="icon-button" aria-label="上一份" title="上一份 · Shift+K" disabled={!documents.length} onClick={() => goTo(-1)}><ArrowLeft size={15} /></button>
            <button className="icon-button" aria-label="下一份" title="下一份 · Shift+J" disabled={!documents.length} onClick={() => goTo(1)}><ArrowRight size={15} /></button>
          </div>
          <div className="reader-topbar-title">
            <span>{selected ? documentKindLabel(selected.kind) : ""}{selected?.course ? " · " + selected.course : ""}</span>
            <h2>{selected?.title || selected?.source || "资料"}</h2>
          </div>
          <div className="reader-topbar-actions">
            {selected?.collection === "material" && effectiveExtractionStatus(selected) === "not_started" && (
              <button className="primary-button reader-extract" disabled={startingExtractionId === selected.document_id || !sections.length} onClick={() => void extractAndReview(selected)}><Sparkles size={15} />提取概念</button>
            )}
            {selected?.collection === "material" && effectiveExtractionStatus(selected) === "review" && (
              <button className="primary-button reader-extract" onClick={() => openExtractionReview(selected, extractionStatuses[selected.document_id]!)}><Sparkles size={15} />审查概念 · {extractionStatuses[selected.document_id]?.pending_count || 0}</button>
            )}
            {selected?.collection === "material" && effectiveExtractionStatus(selected) === "completed" && (
              <button className="quiet-button reader-extract status-completed" onClick={() => navigate("/knowledge-map")}><CheckCircle2 size={15} />已提取 · 查看图谱</button>
            )}
            {selected?.collection === "material" && (effectiveExtractionStatus(selected) === "failed" || effectiveExtractionStatus(selected) === "stale") && (
              <button className="primary-button reader-extract" disabled={startingExtractionId === selected.document_id || !sections.length} onClick={() => void extractAndReview(selected, true)}><RefreshCw size={15} />重新提取</button>
            )}
            {editAction && (
              <details className="reader-more-actions">
                <summary aria-label="更多操作" title="更多操作">⋯</summary>
                <div>{editAction}</div>
              </details>
            )}
          </div>
        </header>

        {openIds.length > 1 && (
          <div className="reader-tabs" onWheel={(e) => { e.currentTarget.scrollLeft += e.deltaY; }}>
            {openIds.map((tabId) => {
              const doc = documents.find((d) => d.document_id === tabId);
              return (
                <button
                  key={tabId}
                  className={"reader-tab" + (tabId === selectedId ? " active" : "")}
                  onClick={() => navigate("/library/read/" + tabId + "?collection=" + collection)}
                  onDoubleClick={() => closeTab(tabId)}
                >
                  {doc?.title || doc?.source || "资料"}
                </button>
              );
            })}
          </div>
        )}

        {error && <ErrorNotice message={error} />}

        {loading ? (
          <LoadingState label="正在读取资料…" state="reading" />
        ) : !selected ? (
          <EmptyState compact title="资料不存在" description="这份资料可能已被归档。" state="resting" />
        ) : (
          <DocumentReader
            documentId={selected.document_id}
            collection={collection}
            chunkId={chunkParam}
            documentSummary={selected}
            scrollRef={pageRef}
            onError={setError}
            onSectionsLoaded={setSections}
            reloadToken={reloadToken}
          />
        )}
      </div>
      {editingDocumentId && selected && (
        <DocumentEditor
          documentId={editingDocumentId}
          title={selected.title || selected.source}
          onClose={() => setEditingDocumentId(null)}
          onSaved={() => {
            setEditingDocumentId(null);
            void loadDocuments();
            // 阅读区自己按这个信号重取小节（原来是在这里直接 setSections）。
            setReloadToken((token) => token + 1);
          }}
        />
      )}
    </section>
  );
}
