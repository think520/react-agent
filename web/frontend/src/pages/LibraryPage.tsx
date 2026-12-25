import { useCallback, useEffect, useRef, useState } from "react";
import { FilePlus2, FolderOpen } from "lucide-react";
import { useNavigate, useOutletContext, useSearchParams } from "react-router-dom";
import { ImportDropZone } from "../components/ImportDropZone";
import { BatchExtractModal } from "../components/BatchExtractModal";
import { DocumentEditor } from "../components/DocumentEditor";

import type { AppOutletContext } from "../components/AppShell";
import { LibraryTreePanel } from "./library/LibraryTreePanel";
import { LibraryHeader } from "./library/LibraryHeader";
import { LibraryReadingArea } from "./library/LibraryReadingArea";
import { createLibraryMaterialActions } from "./library/libraryActions";
import { BrandIllustration, EmptyState, ErrorNotice, LoadingState } from "../components/common";
import { api } from "../lib/api";
import type { ArchivedEntry, KnowledgeSyncSummary, KnowledgeTree, OrganizationBatch, OrganizationProposal } from "../lib/api";
import { useReaderTabsStore } from "../stores/readerTabsStore";
import { notifyInfo } from "../stores/noticeStore";
import { useConfirm } from "../ui/Modal";
import type { DocumentExtractionStatus, DocumentSection, DocumentSummary } from "../types";

export function LibraryPage() {
  const {
    activeLibrary,
    libraries,
    openLibrarySetup,
    switchLibrary,
    startDocumentImport,
    documentImporting,
    documentImportNotice,
    documentImportError,
    documentImportErrorCode,
    documentImportDuplicateCount,
    importDuplicatesAsCopies,
    documentImportVersion,
    importDroppedFiles,
    documentImportProgress,
    cancelDocumentImport,
    documentImportResults,
    documentImportCanRetry,
    retryFailedImports,
    dismissImportReport,
    setDocumentScope,
  } = useOutletContext<AppOutletContext>();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { confirm, confirmElement } = useConfirm();
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [sections, setSections] = useState<DocumentSection[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [syncingFolder, setSyncingFolder] = useState(false);
  const [syncSummary, setSyncSummary] = useState<KnowledgeSyncSummary | null>(null);
  const [tree, setTree] = useState<KnowledgeTree | null>(null);
  const [selectedFolder, setSelectedFolder] = useState("");
  const [archive, setArchive] = useState<ArchivedEntry[]>([]);
  const [organizeProposals, setOrganizeProposals] = useState<OrganizationProposal[] | null>(null);
  const [organizePending, setOrganizePending] = useState<OrganizationBatch | null>(null);
  const [organizeBusy, setOrganizeBusy] = useState(false);
  const [organizeSource, setOrganizeSource] = useState("");
  const [organizeDegraded, setOrganizeDegraded] = useState("");
  const openIds = useReaderTabsStore((state) => state.openIds);
  const openTab = useReaderTabsStore((state) => state.open);
  const closeTab = useReaderTabsStore((state) => state.close);
  const scrollFor = useReaderTabsStore((state) => state.scrollFor);
  const [treeCollapsed, setTreeCollapsed] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("bobodan:library-tree:collapsed") === "1";
    } catch {
      return false;
    }
  });
  const [editingDocumentId, setEditingDocumentId] = useState<string | null>(null);
  const [readerReloadToken, setReaderReloadToken] = useState(0);
  const [startingExtractionId, setStartingExtractionId] = useState<string | null>(null);
  const [extractionStatuses, setExtractionStatuses] = useState<Record<string, DocumentExtractionStatus>>({});
  const [extractionPollTick, setExtractionPollTick] = useState(0);
  const [batchExtractFilenames, setBatchExtractFilenames] = useState<string[] | null>(null);
  const [documentQuery, setDocumentQuery] = useState("");
  const [hits, setHits] = useState<Array<{ chunk_id: string; document_id: string; collection?: string; title?: string; source?: string; text?: string }>>([]);
  const [hitsError, setHitsError] = useState(false);
  const [hitsSearchedQuery, setHitsSearchedQuery] = useState("");
  const readerScrollRef = useRef<HTMLElement | null>(null);
  const selectedIdRef = useRef(selectedId);
  const searchParamsRef = useRef(searchParams);
  useEffect(() => { selectedIdRef.current = selectedId; }, [selectedId]);
  useEffect(() => { searchParamsRef.current = searchParams; }, [searchParams]);

  const loadDocuments = useCallback(async () => {
    if (!activeLibrary) {
      setDocuments([]);
      setSelectedId(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const nextDocuments = await api.documents("material");
      setDocuments(nextDocuments);
      const requested = searchParamsRef.current.get("document");
      const requestedTitle = searchParamsRef.current.get("title");
      const requestedDocument = nextDocuments.find((item) => item.document_id === requested)
        || nextDocuments.find((item) => item.title === requestedTitle);
      const nextSelected = requestedDocument?.document_id
        || nextDocuments.find((item) => item.document_id === selectedIdRef.current)?.document_id
        || null;
      if (requestedDocument) openTab(requestedDocument.document_id);
      setSelectedId(nextSelected);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "无法读取资料库。");
    } finally {
      setLoading(false);
    }
  }, [activeLibrary, openTab]);

  useEffect(() => { void loadDocuments(); }, [documentImportVersion, loadDocuments]);

  const loadArchive = useCallback(async () => {
    if (!activeLibrary) {
      setArchive([]);
      return;
    }
    try {
      const result = await api.knowledgeArchive();
      setArchive(result.entries);
    } catch {
      setArchive([]);
    }
  }, [activeLibrary]);

  useEffect(() => { void loadArchive(); }, [loadArchive]);

  const loadTree = useCallback(async () => {
    if (!activeLibrary) {
      setTree(null);
      return;
    }
    try {
      const result = await api.knowledgeTree();
      setTree(result.tree);
    } catch {
      setTree(null);
    }
  }, [activeLibrary]);

  const loadOrganizeState = useCallback(async () => {
    if (!activeLibrary) {
      setOrganizePending(null);
      return;
    }
    try {
      setOrganizePending((await api.organizationState()).pending_undo);
    } catch {
      setOrganizePending(null);
    }
  }, [activeLibrary]);
  useEffect(() => { void loadOrganizeState(); }, [loadOrganizeState]);
  useEffect(() => {
    try {
      window.localStorage.setItem("bobodan:library-tree:collapsed", treeCollapsed ? "1" : "0");
    } catch {
      // ignore storage errors
    }
  }, [treeCollapsed]);

  useEffect(() => { void loadTree(); }, [loadTree, documentImportVersion]);

  useEffect(() => {
    if (!activeLibrary) {
      setExtractionStatuses({});
      return;
    }
    let cancelled = false;
    let timer: number | undefined;

    async function refreshExtractionStatuses() {
      try {
        const result = await api.graphExtractionStatuses();
        if (cancelled) return;
        setExtractionStatuses(result.documents);
        if (Object.values(result.documents).some((item) => item.status === "extracting")) {
          timer = window.setTimeout(refreshExtractionStatuses, 1500);
        }
      } catch {
        // Extraction status should not block reading the library.
      }
    }

    void refreshExtractionStatuses();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [activeLibrary, extractionPollTick]);

  useEffect(() => {
    setSections([]);
  }, [selectedId]);

  const restoredRef = useRef<string | null>(null);
  useEffect(() => {
    if (!selectedId || sections.length === 0) return;
    if (restoredRef.current === selectedId) return;
    restoredRef.current = selectedId;
    const element = readerScrollRef.current;
    if (!element) return;
    const target = scrollFor(selectedId);
    if (target <= 0) return;
    element.scrollTop = target;
  }, [selectedId, sections.length, scrollFor]);

  const selected = documents.find((document) => document.document_id === selectedId);

  useEffect(() => {
    const query = documentQuery.trim();
    if (query.length < 2) { setHits([]); setHitsError(false); setHitsSearchedQuery(""); return; }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void api.searchKnowledge(query, "material")
        .then((result) => {
          if (!cancelled) {
            setHits((result.results || []).slice(0, 5));
            setHitsError(false);
            setHitsSearchedQuery(query);
          }
        })
        .catch(() => {
          if (!cancelled) {
            setHits([]);
            setHitsError(true);
            setHitsSearchedQuery(query);
          }
        });
    }, 300);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [documentQuery]);

  const {
    selectDocument,
    askAboutDocument,
    openExtractionReview,
    extractAndReview,
    retryFailedSections,
    createFolder,
    deleteFolder,
    moveDocument,
    archiveDocument,
    restoreArchived,
    loadOrganizeProposals,
    loadAiProposals,
    applyProposal,
    undoOrganize,
    syncLibraryFolder,
    effectiveExtractionStatus,
  // eslint-disable-next-line react-hooks/refs -- factory only stores values; refs are read inside handlers
  } = createLibraryMaterialActions({
    openTab,
    setSelectedId,
    setSearchParams,
    selected,
    sections,
    extractionStatuses,
    setExtractionStatuses,
    startingExtractionId,
    setStartingExtractionId,
    selectedFolder,
    setSelectedFolder,
    syncingFolder,
    setSyncingFolder,
    setSyncSummary,
    activeLibrary,
    navigate,
    loadTree,
    loadDocuments,
    loadArchive,
    loadOrganizeState,
    setDocumentScope,
    setError,
    setNotice,
    setOrganizeBusy,
    setOrganizeProposals,
    setOrganizeSource,
    setOrganizeDegraded,
    confirm,
  });

  return (
    <section className="page-scroll library-scroll">
      <div className="page-container library-container">
        <LibraryHeader
          activeLibrary={activeLibrary}
          libraries={libraries}
          loadDocuments={loadDocuments}
          openLibrarySetup={openLibrarySetup}
          switchLibrary={switchLibrary}
          startDocumentImport={startDocumentImport}
          documentImporting={documentImporting}
          documentImportNotice={documentImportNotice}
          documentImportError={documentImportError}
          documentImportErrorCode={documentImportErrorCode}
          documentImportDuplicateCount={documentImportDuplicateCount}
          importDuplicatesAsCopies={importDuplicatesAsCopies}
          documentImportProgress={documentImportProgress}
          documentImportResults={documentImportResults}
          documentImportCanRetry={documentImportCanRetry}
          cancelDocumentImport={cancelDocumentImport}
          retryFailedImports={retryFailedImports}
          dismissImportReport={dismissImportReport}
          onBatchExtract={(filenames) => setBatchExtractFilenames(filenames)}
          onOpenForOcr={(filename) => {
            const targetName = filename.split(/[\\/]/).pop()?.toLocaleLowerCase() || filename.toLocaleLowerCase();
            const found = documents.find((doc) => {
              const sourceBase = (doc.source || "").split(/[\\/]/).pop()?.toLocaleLowerCase() || "";
              const relBase = (doc.relative_path || "").split(/[\\/]/).pop()?.toLocaleLowerCase() || "";
              return doc.collection === "material" && (sourceBase === targetName || relBase === targetName);
            });
            if (found) {
              selectDocument(found.document_id);
              dismissImportReport();
            } else {
              setNotice(`请先在左侧资料树中打开「${filename}」，在阅读器顶栏点击「DeepSeek OCR 识别」。`);
            }
          }}
          tree={tree}
          treeCollapsed={treeCollapsed}
          setTreeCollapsed={setTreeCollapsed}
          notice={notice}
          confirmElement={confirmElement}
          syncSummary={syncSummary}
          syncingFolder={syncingFolder}
          setSyncSummary={setSyncSummary}
          syncLibraryFolder={syncLibraryFolder}
        />
        {error && <ErrorNotice message={error} action={<button className="quiet-button" onClick={() => void loadDocuments()}>重试</button>} />}
        <ImportDropZone onFiles={importDroppedFiles} enabled={Boolean(activeLibrary)}>
          {loading ? (
            <div className="illustrated-loading">
              <BrandIllustration state="reading" size={76} />
              <LoadingState label="正在读取本地资料…" />
            </div>
          ) : documents.length ? (
            <div className={"library-workspace list-only" + (tree && !treeCollapsed ? " with-tree" : "")}>
              {tree && !treeCollapsed && (
                <LibraryTreePanel
                  archive={archive}
                  restoreArchived={restoreArchived}
                  tree={tree}
                  documentQuery={documentQuery}
                  setDocumentQuery={setDocumentQuery}
                  hits={hits}
                  hitsError={hitsError}
                  hitsEmpty={!hitsError && hits.length === 0 && hitsSearchedQuery === documentQuery.trim() && documentQuery.trim().length >= 2}
                  navigate={navigate}
                  selectedFolder={selectedFolder}
                  setSelectedFolder={setSelectedFolder}
                  selectedId={selectedId}
                  selectDocument={selectDocument}
                  moveDocument={moveDocument}
                  archiveDocument={archiveDocument}
                  createFolder={createFolder}
                  deleteFolder={deleteFolder}
                  organizeProposals={organizeProposals}
                  organizeBusy={organizeBusy}
                  organizeSource={organizeSource}
                  organizeDegraded={organizeDegraded}
                  organizePending={organizePending}
                  loadOrganizeProposals={loadOrganizeProposals}
                  loadAiProposals={loadAiProposals}
                  applyProposal={applyProposal}
                  undoOrganize={undoOrganize}
                />
              )}
              <LibraryReadingArea
                retryFailedSections={retryFailedSections}
                searchParams={searchParams}
                setError={setError}
                setSections={setSections}
                onDocumentUpdated={(updated) => {
                  setDocuments((current) => current.map((doc) => (
                    doc.document_id === updated.document_id ? { ...doc, ...updated } : doc
                  )));
                  void Promise.all([loadTree(), loadDocuments()]);
                }}
                readerReloadToken={readerReloadToken}
                askAboutDocument={askAboutDocument}
                setEditingDocumentId={setEditingDocumentId}
                closeTab={closeTab}
                openIds={openIds}
                documents={documents}
                effectiveExtractionStatus={effectiveExtractionStatus}
                extractAndReview={extractAndReview}
                extractionStatuses={extractionStatuses}
                navigate={navigate}
                openExtractionReview={openExtractionReview}
                readerScrollRef={readerScrollRef}
                sections={sections}
                selectDocument={selectDocument}
                selected={selected}
                selectedId={selectedId}
                setSelectedId={setSelectedId}
                startingExtractionId={startingExtractionId}
                tabsReady={!loading}
              />
            </div>
          ) : (
            <EmptyState
              state="reading"
              title="先放进第一份学习资料"
              description="支持 Markdown、PDF、Word 和 PowerPoint。没有资料库也没关系，选择文件后会继续引导。"
              action={
                <div className="library-empty-actions">
                  <button className="primary-button" onClick={startDocumentImport}><FilePlus2 size={17} />导入资料</button>
                  <button className="quiet-button" onClick={() => openLibrarySetup({ initialMode: "open" })}><FolderOpen size={16} />打开或接入已有资料库</button>
                </div>
              }
            />
          )}
        </ImportDropZone>
      </div>
      {editingDocumentId && selected && (
        <DocumentEditor
          documentId={editingDocumentId}
          title={selected.title || selected.source}
          onClose={() => setEditingDocumentId(null)}
          onSaved={() => {
            setEditingDocumentId(null);
            void loadDocuments();
            setReaderReloadToken((token) => token + 1);
          }}
        />
      )}
      {batchExtractFilenames !== null && (
        <BatchExtractModal
          initialFilenames={batchExtractFilenames}
          onClose={() => setBatchExtractFilenames(null)}
          onStarted={(res) => {
            setExtractionPollTick((tick) => tick + 1);
            notifyInfo(
              res.started_count > 0
                ? `已启动 ${res.started_count} 份资料的概念提取，完成后可在知识地图待审查候选里确认。`
                : "所选资料已在提取中或已完成提取。",
            );
          }}
        />
      )}
    </section>
  );
}
