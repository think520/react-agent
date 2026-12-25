/** LibraryPage 头部区：资料库切换、同步文件夹、导入进度与报告。 */
import type { Dispatch, ReactNode, SetStateAction } from "react";
import { CheckCircle2, FolderOpen, FolderTree, Library, MoreHorizontal, RefreshCw, Settings2, Upload } from "lucide-react";

import type { AppOutletContext } from "../../components/AppShell";
import { DropdownSelect } from "../../components/DropdownSelect";
import { ImportReportPanel } from "../../components/ImportReportPanel";
import { ErrorNotice, IconButton } from "../../components/common";
import type { KnowledgeSyncSummary, KnowledgeTree } from "../../lib/api";
import type { LibrarySummary } from "../../types";
import { DesktopMenu } from "../../ui";
import type { createLibraryMaterialActions } from "./libraryActions";

type MaterialActions = ReturnType<typeof createLibraryMaterialActions>;

function SyncSourceList({ title, sources }: { title: string; sources: string[] }) {
  if (sources.length === 0) return null;
  return (
    <div className="library-sync-group">
      <strong>{title} {sources.length}</strong>
      <ul>
        {sources.slice(0, 20).map((source) => <li key={source}>{source}</li>)}
        {sources.length > 20 && <li className="text-faint">…… 其余 {sources.length - 20} 条</li>}
      </ul>
    </div>
  );
}

function progressPercent(progress: { phase: string; filesDone: number; filesTotal: number; sourcesDone: number; sourcesTotal: number }): number {
  const [done, total] = progress.phase === "indexing"
    ? [progress.sourcesDone, progress.sourcesTotal]
    : [progress.filesDone, progress.filesTotal];
  if (!total) return 0;
  return Math.max(0, Math.min(100, Math.round((done / total) * 100)));
}

export interface LibraryHeaderProps {
  activeLibrary: LibrarySummary | null;
  libraries: LibrarySummary[];
  loadDocuments: () => Promise<void>;
  openLibrarySetup: () => void;
  switchLibrary: AppOutletContext["switchLibrary"];
  startDocumentImport: AppOutletContext["startDocumentImport"];
  documentImporting: boolean;
  documentImportNotice: AppOutletContext["documentImportNotice"];
  documentImportError: AppOutletContext["documentImportError"];
  documentImportErrorCode: AppOutletContext["documentImportErrorCode"];
  documentImportDuplicateCount: AppOutletContext["documentImportDuplicateCount"];
  importDuplicatesAsCopies: AppOutletContext["importDuplicatesAsCopies"];
  documentImportProgress: AppOutletContext["documentImportProgress"];
  documentImportResults: AppOutletContext["documentImportResults"];
  documentImportCanRetry: AppOutletContext["documentImportCanRetry"];
  cancelDocumentImport: AppOutletContext["cancelDocumentImport"];
  retryFailedImports: AppOutletContext["retryFailedImports"];
  dismissImportReport: AppOutletContext["dismissImportReport"];
  onBatchExtract?: (filenames: string[]) => void;
  onOpenForOcr?: (filename: string) => void;
  tree: KnowledgeTree | null;
  treeCollapsed: boolean;
  setTreeCollapsed: Dispatch<SetStateAction<boolean>>;
  notice: string;
  confirmElement: ReactNode;
  syncSummary: KnowledgeSyncSummary | null;
  syncingFolder: boolean;
  setSyncSummary: Dispatch<SetStateAction<KnowledgeSyncSummary | null>>;
  syncLibraryFolder: MaterialActions["syncLibraryFolder"];
}

export function LibraryHeader(props: LibraryHeaderProps) {
  const {
    activeLibrary,
    libraries,
    loadDocuments,
    openLibrarySetup,
    switchLibrary,
    startDocumentImport,
    documentImporting,
    documentImportNotice,
    documentImportError,
    documentImportErrorCode,
    documentImportDuplicateCount,
    importDuplicatesAsCopies,
    documentImportProgress,
    documentImportResults,
    documentImportCanRetry,
    cancelDocumentImport,
    retryFailedImports,
    dismissImportReport,
    onBatchExtract,
    onOpenForOcr,
    tree,
    treeCollapsed,
    setTreeCollapsed,
    notice,
    confirmElement,
    syncSummary,
    syncingFolder,
    setSyncSummary,
    syncLibraryFolder,
  } = props;

  return (
    <>
      <header className="library-toolbar">
        <div className="library-toolbar-context">
          <Library size={18} aria-hidden="true" />
          <div>
            <span>资料库</span>
            {libraries.filter((item) => item.available).length > 0 ? (
              <DropdownSelect
                ariaLabel="切换资料库"
                value={activeLibrary?.library_id || ""}
                onChange={(value) => void switchLibrary(value)}
                options={libraries.filter((item) => item.available).map((library) => ({ value: library.library_id, label: library.name }))}
              />
            ) : <strong>尚未创建资料库</strong>}
          </div>
          {tree && (
            <button
              className="quiet-button"
              type="button"
              aria-pressed={!treeCollapsed}
              title={treeCollapsed ? "显示文件夹树" : "收起文件夹树，把宽度留给正文"}
              onClick={() => setTreeCollapsed((collapsed) => !collapsed)}
            >
              <FolderTree size={16} />文件夹
            </button>
          )}
        </div>
        <div className="library-toolbar-actions">
          {activeLibrary && <IconButton label="刷新资料" onClick={() => void loadDocuments()}><RefreshCw size={18} /></IconButton>}
          {activeLibrary && (
            <button className="quiet-button" type="button" disabled={syncingFolder} onClick={() => void syncLibraryFolder()}>
              <FolderOpen size={16} />{syncingFolder ? "正在同步文件夹…" : "同步文件夹"}
            </button>
          )}
          <DesktopMenu
            triggerLabel="更多"
            triggerIcon={<MoreHorizontal size={18} />}
            triggerClassName="desktop-menu-trigger-toolbar"
            align="right"
            items={[
              { id: "setup", label: "资料库管理", icon: <Settings2 size={16} />, onSelect: () => openLibrarySetup() },
            ]}
          />
          <button className="primary-button" disabled={documentImporting} onClick={startDocumentImport}><Upload size={16} />{documentImporting ? "正在建立索引" : "导入资料"}</button>
        </div>
      </header>
      {syncSummary && (
        <section className="library-sync-summary" role="status" aria-live="polite">
          <div className="library-sync-line">
            <CheckCircle2 size={16} />
            <span>
              已扫描 {syncSummary.scanned_files} 份资料：新增 {syncSummary.added_files.length}、更新 {syncSummary.changed_files}、移除{" "}
              {syncSummary.removed_files.length}
              {syncSummary.pending_removal.length > 0 ? `、待确认移除 ${syncSummary.pending_removal.length}` : ""}
              、跳过 {syncSummary.skipped_files.length}（仓库元文件）
              {syncSummary.error_files > 0 ? `、失败 ${syncSummary.error_files}` : ""}
            </span>
            <button className="quiet-button" type="button" onClick={() => setSyncSummary(null)}>收起</button>
          </div>
          {syncSummary.scan_incomplete && (
            <p className="library-sync-warning">
              本次扫描看不全，因此没有移除任何资料：{syncSummary.incomplete_reasons.join("；") || "原因未提供"}
            </p>
          )}
          <details className="library-sync-details">
            <summary>查看明细</summary>
            <div>
              <SyncSourceList title="新增" sources={syncSummary.added_files} />
              <SyncSourceList title="移除" sources={syncSummary.removed_files} />
              <SyncSourceList
                title="内容与现存资料相同（可能是移动或改名）"
                sources={syncSummary.duplicates_cleaned}
              />
              <SyncSourceList title="待确认移除（连续两次缺失才真正移除）" sources={syncSummary.pending_removal} />
              <SyncSourceList title="跳过（仓库元文件）" sources={syncSummary.skipped_files} />
              {syncSummary.errors.length > 0 && (
                <div className="library-sync-group">
                  <strong>失败 {syncSummary.errors.length}</strong>
                  <ul>
                    {syncSummary.errors.slice(0, 20).map((item, index) => (
                      <li key={`${item.source || "unknown"}-${index}`}>{item.source || "（未知来源）"}：{item.error || "原因未提供"}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </details>
        </section>
      )}
      {confirmElement}
      {(documentImportNotice || notice) && (
        <div className="success-notice">
          <CheckCircle2 size={16} />
          <span>{documentImportNotice || notice}</span>
          {documentImportDuplicateCount > 0 && (
            <button className="text-link" type="button" onClick={importDuplicatesAsCopies}>重复文件仍要另存副本</button>
          )}
        </div>
      )}
      {documentImportError && <ErrorNotice message={documentImportError} code={documentImportErrorCode} />}
      {documentImportProgress && (
        <div className="import-progress" role="status">
          <div className="import-progress-body">
            <div className="import-progress-line">
              <strong>{documentImportProgress.phase === "indexing" ? "正在建立索引" : "正在收下文件"}</strong>
              <span className="text-faint">
                {documentImportProgress.phase === "indexing"
                  ? `${documentImportProgress.sourcesDone}/${documentImportProgress.sourcesTotal} 份资料`
                  : `${documentImportProgress.filesDone}/${documentImportProgress.filesTotal} 份文件`}
                {documentImportProgress.current ? ` · ${documentImportProgress.current}` : ""}
              </span>
            </div>
            <div className="import-progress-track" aria-hidden="true">
              <div
                className="import-progress-fill"
                style={{
                  width: `${progressPercent(documentImportProgress)}%`,
                }}
              />
            </div>
          </div>
          <button className="quiet-button" onClick={cancelDocumentImport}>取消导入</button>
        </div>
      )}
      {documentImportResults && (
        <ImportReportPanel
          results={documentImportResults}
          canRetry={documentImportCanRetry}
          onRetryFailed={retryFailedImports}
          onDismiss={dismissImportReport}
          onBatchExtract={onBatchExtract}
          onOpenForOcr={onOpenForOcr}
        />
      )}
    </>
  );
}
