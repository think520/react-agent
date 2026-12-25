import { useCallback, useEffect, useState, type DragEvent } from "react";
import { ExternalLink, RefreshCw, Search, Upload, X } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { api, type KnowledgeTree, type KnowledgeTreeFile } from "../../lib/api";
import { setReferences, useChatUiStore } from "../../stores/chatStore";
import { notifyError, notifyInfo } from "../../stores/noticeStore";
import { LibraryTree } from "../LibraryTree";
import type { LibrarySummary } from "../../types";

export interface ChatWorkspaceFilesTabProps {
  activeLibrary: LibrarySummary | null;
  documentImportVersion: number;
  documentImporting: boolean;
  selectedDocumentIds: string[];
  activeDocumentId?: string | null;
  revealDocumentId?: string | null;
  onToggleDocumentScope: (documentId: string) => void;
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
  const [dragging, setDragging] = useState(false);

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

  useEffect(() => {
    void loadTree();
  }, [loadTree, documentImportVersion]);

  async function handleSync() {
    if (!activeLibrary || syncing) return;
    setSyncing(true);
    try {
      const summary = await api.syncLibrary(activeLibrary.library_id);
      await Promise.all([loadTree(), onReloadScopedData()]);
      const added = summary.added_files?.length ?? 0;
      const changed = summary.changed_files ?? 0;
      const removed = summary.removed_files?.length ?? 0;
      if (added || changed || removed) {
        notifyInfo(`同步完成：新增 ${added} 份，更新 ${changed} 份，移除 ${removed} 份。`);
      } else {
        notifyInfo("当前项目文件已是最新，无需更新索引。");
      }
    } catch (reason) {
      notifyError(reason instanceof Error ? reason.message : "同步项目文件失败，请稍后重试。");
    } finally {
      setSyncing(false);
    }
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
    if (!event.dataTransfer?.files?.length) return;
    event.preventDefault();
    setDragging(false);
    onDropFiles(Array.from(event.dataTransfer.files));
  }

  const hasFiles = Boolean(tree && (tree.children.length > 0 || tree.files.length > 0));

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
            aria-label="筛选项目文件"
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
            className="workspace-mini-btn"
            disabled={!activeLibrary || syncing}
            title="扫描本地文件夹并增量同步索引"
            onClick={() => void handleSync()}
          >
            <RefreshCw size={13} className={syncing ? "is-spinning" : ""} />
            <span>{syncing ? "同步中" : "同步"}</span>
          </button>
          <button
            type="button"
            className="workspace-mini-btn"
            disabled={documentImporting}
            title="导入本地文件到当前学习项目"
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
            <p>先在左下角选择或新建一个学习项目文件夹。</p>
          </div>
        ) : loading && !tree ? (
          <div className="workspace-empty">
            <p>正在读取项目目录…</p>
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
            onReferenceDocument={handleReferenceFile}
            onOpenDocument={(docId) => onOpenDocument(docId)}
          />
        ) : (
          <div className="workspace-empty">
            <p>当前项目文件夹里还没有资料。把文件拖到这里、点上方「导入」，或直接放到电脑文件夹后点「同步」。</p>
            <button type="button" className="quiet-button" onClick={onStartImport}>
              <Upload size={14} />导入第一份资料
            </button>
          </div>
        )}
      </div>

      {dragging && (
        <div className="workspace-drop-hint" aria-hidden="true">
          松开即可导入到当前学习项目
        </div>
      )}
    </div>
  );
}
