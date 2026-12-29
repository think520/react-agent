import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import { ExternalLink, RefreshCw, Search, Upload, X } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { api, type KnowledgeTree, type KnowledgeTreeFile, type KnowledgeTreeFolder, type LibrarySyncStatus } from "../../lib/api";
import { resolveDroppedFiles } from "../../lib/dropFiles";
import { setReferences, useChatUiStore } from "../../stores/chatStore";
import { notifyError, notifyInfo } from "../../stores/noticeStore";
import { collectFiles, LibraryTree } from "../LibraryTree";
import type { LibrarySummary } from "../../types";

const SYNC_CHECK_THROTTLE_MS = 3000;

export interface ChatWorkspaceFilesTabProps {
  activeLibrary: LibrarySummary | null;
  documentImportVersion: number;
  documentImporting: boolean;
  selectedDocumentIds: string[];
  activeDocumentId?: string | null;
  revealDocumentId?: string | null;
  onToggleDocumentScope: (documentId: string) => void;
  onSetDocumentScope: (documentIds: string[]) => void;
  onClearDocumentScope: () => void;
  onOpenDocument: (documentId: string, title?: string) => void;
  onStartImport: () => void;
  onDropFiles: (files: File[]) => void;
  onReloadScopedData: () => Promise<void>;
}

export function ChatWorkspaceFilesTab({
  activeLibrary,
  documentImportVersion,
  documentImporting,
  selectedDocumentIds,
  activeDocumentId,
  revealDocumentId,
  onToggleDocumentScope,
  onSetDocumentScope,
  onClearDocumentScope,
  onOpenDocument,
  onStartImport,
  onDropFiles,
  onReloadScopedData,
}: ChatWorkspaceFilesTabProps) {
  const navigate = useNavigate();
  const [tree, setTree] = useState<KnowledgeTree | null>(null);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [selectedFolder, setSelectedFolder] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [syncStatus, setSyncStatus] = useState<LibrarySyncStatus | null>(null);
  const [dragging, setDragging] = useState(false);
  const lastStatusCheckAt = useRef(0);

  const loadTree = useCallback(async () => {
    if (!activeLibrary) {
      setTree(null);
      return;
    }
    setLoading(true);
    try {
      const result = await api.knowledgeTree();
      setTree(result.tree);
    } catch {
      setTree(null);
    } finally {
      setLoading(false);
    }
  }, [activeLibrary]);

  const checkSyncStatus = useCallback(async (force = false) => {
    if (!activeLibrary) {
      setSyncStatus(null);
      return;
    }
    const now = Date.now();
    if (!force && now - lastStatusCheckAt.current < SYNC_CHECK_THROTTLE_MS) return;
    lastStatusCheckAt.current = now;
    try {
      const next = await api.librarySyncStatus(activeLibrary.library_id);
      setSyncStatus(next);
    } catch {
      // 探测失败不干扰主流程
    }
  }, [activeLibrary]);

  useEffect(() => {
    void loadTree();
    void checkSyncStatus(true);
  }, [loadTree, checkSyncStatus, documentImportVersion]);

  // 切回窗口 / 标签页重新可见时自动做一次轻量外部变动探测（Q5 定案）
  useEffect(() => {
    if (!activeLibrary) return;
    const onFocus = () => { void checkSyncStatus(false); };
    const onVisibility = () => {
      if (document.visibilityState === "visible") void checkSyncStatus(false);
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [activeLibrary, checkSyncStatus]);

  async function handleSync() {
    if (!activeLibrary || syncing) return;
    setSyncing(true);
    try {
      const summary = await api.syncLibrary(activeLibrary.library_id);
      setSyncStatus({
        ok: true,
        dirty: false,
        added_count: 0,
        modified_count: 0,
        removed_count: 0,
        total_changes: 0,
        sample_changes: [],
        truncated: false,
      });
      await Promise.all([loadTree(), onReloadScopedData()]);
      const added = summary.added_files?.length ?? 0;
      const changed = summary.changed_files ?? 0;
      const removed = summary.removed_files?.length ?? 0;
      if (added || changed || removed) {
        notifyInfo(`同步完成：新增 ${added} 份，更新 ${changed} 份，移除 ${removed} 份。`);
      } else {
        notifyInfo("当前资料库文件已是最新，无需更新索引。");
      }
    } catch (reason) {
      notifyError(reason instanceof Error ? reason.message : "同步资料库文件失败，请稍后重试。");
    } finally {
      setSyncing(false);
    }
  }

  function handleToggleFolderScope(folder: KnowledgeTreeFolder) {
    const folderDocIds = collectFiles(folder)
      .map((file) => file.document_id)
      .filter((id): id is string => Boolean(id));
    if (!folderDocIds.length) return;
    const allSelected = folderDocIds.every((id) => selectedDocumentIds.includes(id));
    if (allSelected) {
      const folderSet = new Set(folderDocIds);
      onSetDocumentScope(selectedDocumentIds.filter((id) => !folderSet.has(id)));
      notifyInfo(`已取消聚焦目录「${folder.name}」`);
      return;
    }
    onSetDocumentScope(folderDocIds);
    notifyInfo(`本轮已聚焦目录「${folder.name}」（${folderDocIds.length} 份资料）`);
  }

  function handleReferenceFile(file: KnowledgeTreeFile) {
    if (!file.document_id) return;
    const current = useChatUiStore.getState().references;
    if (current.some((ref) => ref.type === "document" && ref.id === file.document_id)) {
      notifyInfo(`已引用资料「${file.title || file.name}」`);
      return;
    }
    if (current.filter((ref) => ref.type === "document").length >= 8) {
      notifyError("每条消息最多引用 8 份资料。");
      return;
    }
    setReferences((list) => [
      ...list,
      { type: "document" as const, id: file.document_id as string, title: file.title || file.name, collection: "material" as const },
    ].slice(0, 12));
    notifyInfo(`已将「${file.title || file.name}」加入对话引用`);
  }

  function handleDragOver(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer?.types?.includes("Files")) return;
    event.preventDefault();
    if (!dragging) setDragging(true);
  }

  function handleDragLeave(event: DragEvent<HTMLDivElement>) {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setDragging(false);
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    const dt = event.dataTransfer;
    if (!dt?.types?.includes("Files") && !dt?.files?.length && !dt?.items?.length) return;
    event.preventDefault();
    setDragging(false);
    resolveDroppedFiles(dt, onDropFiles);
  }

  const hasFiles = Boolean(tree && (tree.children.length > 0 || tree.files.length > 0));
  const pendingChanges = syncStatus?.dirty ? syncStatus.total_changes : 0;
  const syncTooltip = pendingChanges > 0
    ? `检测到 ${pendingChanges} 份外部文件变动（新增 ${syncStatus?.added_count || 0} · 更新 ${syncStatus?.modified_count || 0} · 移除 ${syncStatus?.removed_count || 0}），点击增量同步`
    : "扫描本地文件夹并增量同步索引";

  return (
    <div
      className={`workspace-tab-pane workspace-files-pane${dragging ? " is-dragging" : ""}`}
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      <div className="workspace-toolbar">
        <label className="workspace-search">
          <Search size={13} />
          <input
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="筛选文件…"
            aria-label="筛选资料库文件"
          />
          {query && (
            <button type="button" className="workspace-search-clear" aria-label="清空筛选" onClick={() => setQuery("")}>
              <X size={12} />
            </button>
          )}
        </label>
        <div className="workspace-toolbar-actions">
          <button
            type="button"
            className={`workspace-mini-btn${pendingChanges > 0 ? " has-updates" : ""}`}
            disabled={!activeLibrary || syncing}
            title={syncTooltip}
            aria-label={pendingChanges > 0 ? `同步（检测到 ${pendingChanges} 份外部变动）` : "同步资料库文件"}
            onClick={() => void handleSync()}
          >
            <RefreshCw size={13} className={syncing ? "is-spinning" : ""} />
            <span>{syncing ? "同步中" : "同步"}</span>
            {pendingChanges > 0 && <span className="workspace-sync-dot" aria-hidden="true" />}
          </button>
          <button
            type="button"
            className="workspace-mini-btn"
            disabled={documentImporting}
            title="导入本地文件到当前资料库"
            onClick={onStartImport}
          >
            <Upload size={13} />
            <span>导入</span>
          </button>
          <button
            type="button"
            className="workspace-mini-btn"
            title="打开完整资料库页面进行批量管理与整理"
            onClick={() => navigate("/library")}
          >
            <span>管理</span>
            <ExternalLink size={12} />
          </button>
        </div>
      </div>

      {selectedDocumentIds.length > 0 && (
        <div className="workspace-scope-bar">
          <span>已选 {selectedDocumentIds.length} 份本轮优先资料</span>
          <button type="button" onClick={onClearDocumentScope}>清空</button>
        </div>
      )}

      <div className="workspace-scroll">
        {!activeLibrary ? (
          <div className="workspace-empty">
            <p>先在左下角选择或新建一个资料库文件夹。</p>
          </div>
        ) : loading && !tree ? (
          <div className="workspace-empty">
            <p>正在读取资料库目录…</p>
          </div>
        ) : hasFiles && tree ? (
          <LibraryTree
            tree={tree}
            query={query}
            compact
            selectedFolder={selectedFolder}
            onSelectFolder={setSelectedFolder}
            activeDocumentId={activeDocumentId}
            revealDocumentId={revealDocumentId}
            selectedDocumentIds={selectedDocumentIds}
            onToggleDocumentScope={onToggleDocumentScope}
            onToggleFolderScope={handleToggleFolderScope}
            onReferenceDocument={handleReferenceFile}
            onOpenDocument={(docId) => onOpenDocument(docId)}
          />
        ) : (
          <div className="workspace-empty">
            <p>当前资料库文件夹里还没有资料。把文件拖到这里、点上方「导入」，或直接放到电脑文件夹后点「同步」。</p>
            <button type="button" className="quiet-button" onClick={onStartImport}>
              <Upload size={14} />导入第一份资料
            </button>
          </div>
        )}
      </div>

      {dragging && (
        <div className="workspace-drop-hint" aria-hidden="true">
          松开即可导入到当前资料库
        </div>
      )}
    </div>
  );
}
