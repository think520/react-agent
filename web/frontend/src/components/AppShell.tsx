import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, Keyboard, Menu, PanelLeft, PanelRight, Plus, Search, Settings } from "lucide-react";
import { NavLink, Outlet, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { api, setActiveLibraryId } from "../lib/api";
import { useDocumentImport } from "../hooks/useDocumentImport";
import { useBackendHealth } from "../hooks/useBackendHealth";
import { useLayoutTier } from "../hooks/useLayoutTier";
import { useReviewReminder } from "../hooks/useReviewReminder";
import { useStableCallback } from "../hooks/useStableCallback";
import { useAppearanceSync } from "../hooks/useAppearanceSync";
import { toErrorMessage } from "../lib/errors";
import { notifyError } from "../stores/noticeStore";
import { resetChatUiState, useChatUiStore } from "../stores/chatStore";
import { useHandoffStore } from "../stores/handoffStore";
import { useRagBackfillStore } from "../stores/ragBackfillStore";
import { useReaderTabsStore } from "../stores/readerTabsStore";
import { useUiStore } from "../stores/uiStore";
import { useConfirm } from "../ui/Modal";
import type { ActivePracticeSummary, Attribution, ChatSessionSummary, DataLoadStatus, DocumentSummary, KnowledgeContext, LibraryMigrationPreview, LibrarySummary, PersonalKnowledgeItem, ReviewQueue, SettingsSummary, SourceRef } from "../types";
import { IconBox, IconButton, LoadingState } from "./common";
import { recordRecentSession } from "../lib/recentSessions";
import { ProjectSwitcher } from "./ProjectSwitcher";
import { SessionRail } from "./SessionRail";
import { NoticeCenter } from "./NoticeCenter";
import { navItems, pageMeta } from "./shell/nav";

// Wave C1: code-split heavy dialogs & chat right workspace so main entry stays <= 110 KB gz.
const CommandPalette = lazy(() => import("./CommandPalette").then((m) => ({ default: m.CommandPalette })));
const OnboardingDialog = lazy(() => import("./OnboardingDialog").then((m) => ({ default: m.OnboardingDialog })));
const ShortcutsDialog = lazy(() => import("./ShortcutsDialog").then((m) => ({ default: m.ShortcutsDialog })));
const LibrarySetupDialog = lazy(() => import("./LibrarySetupDialog").then((m) => ({ default: m.LibrarySetupDialog })));
const SettingsDialog = lazy(() => import("./SettingsDialog").then((m) => ({ default: m.SettingsDialog })));
const SettingsUnavailableDialog = lazy(() => import("./SettingsDialog").then((m) => ({ default: m.SettingsUnavailableDialog })));
const ContextPanel = lazy(() => import("./shell/ContextPanel").then((m) => ({ default: m.ContextPanel })));

import type { AppOutletContext } from "./shell/types";
export type { AppOutletContext, LibrarySetupOptions } from "./shell/types";

export function AppShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const params = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const section = location.pathname.split("/")[1] || "chat";
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [settings, setSettings] = useState<SettingsSummary | null>(null);
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [initialDataLoaded, setInitialDataLoaded] = useState(false);
  const [documentsUnavailable, setDocumentsUnavailable] = useState(false);
  const [review, setReview] = useState<ReviewQueue | null>(null);
  const [reviewStatus, setReviewStatus] = useState<DataLoadStatus>("loading");
  const [activePractices, setActivePractices] = useState<ActivePracticeSummary[]>([]);
  const [activePracticeStatus, setActivePracticeStatus] = useState<DataLoadStatus>("loading");
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const previewTimer = useRef<number | null>(null);
  const [loadingSessions, setLoadingSessions] = useState(true);
  const [libraries, setLibraries] = useState<LibrarySummary[]>([]);
  const [activeLibrary, setActiveLibrary] = useState<LibrarySummary | null>(null);
  const [librarySwitchRevision, setLibrarySwitchRevision] = useState(0);
  const { confirm, confirmElement } = useConfirm();
  // E8：留下这次"需要处理"的文件对象，才能提供真正的重试（而不是假按钮）。
  const settingsButtonRef = useRef<HTMLButtonElement>(null);

  // Cross-cutting UI state lives in the store (persisted keys included).
  const selectedDocumentIds = useUiStore((state) => state.documentScope);
  const toggleDocumentScope = useUiStore((state) => state.toggleDocumentScope);
  const setDocumentScope = useUiStore((state) => state.setDocumentScope);
  const clearDocumentScope = useUiStore((state) => state.clearDocumentScope);
  const pruneDocumentScope = useUiStore((state) => state.pruneDocumentScope);
  const leftSavedOpen = useUiStore((state) => state.leftSidebarOpen);
  const rightSavedOpen = useUiStore((state) => state.rightSidebarOpen);
  const setPanelOpen = useUiStore((state) => state.setPanelOpen);
  const sidebarOpen = useUiStore((state) => state.mobileSidebarOpen);
  const setSidebarOpen = useUiStore((state) => state.setMobileSidebarOpen);
  const contextOpen = useUiStore((state) => state.mobileContextOpen);
  const setContextOpen = useUiStore((state) => state.setMobileContextOpen);
  const leftPreview = useUiStore((state) => state.leftPreview);
  const rightPreview = useUiStore((state) => state.rightPreview);
  const setPreview = useUiStore((state) => state.setPreview);
  const togglePreview = useUiStore((state) => state.togglePreview);
  const setLearningProfile = useUiStore((state) => state.setLearningProfile);
  const onboardingOpen = useUiStore((state) => state.onboardingOpen);
  const setOnboardingOpen = useUiStore((state) => state.setOnboardingOpen);
  const librarySetup = useUiStore((state) => state.librarySetup);
  const openLibrarySetup = useUiStore((state) => state.openLibrarySetup);
  const closeLibrarySetup = useUiStore((state) => state.closeLibrarySetup);
  const conceptDetailId = useUiStore((state) => state.conceptDetailId);
  const setConceptDetailId = useUiStore((state) => state.setConceptDetailId);
  const knowledgeContext = useUiStore((state) => state.knowledgeContext);
  const setKnowledgeContext = useUiStore((state) => state.setKnowledgeContext);
  const sourceContext = useUiStore((state) => state.sourceContext);
  const setSourceContext = useUiStore((state) => state.setSourceContext);
  const setWorkspaceTab = useUiStore((state) => state.setWorkspaceTab);
  const workspacePreview = useUiStore((state) => state.workspacePreview);
  const setWorkspacePreview = useUiStore((state) => state.setWorkspacePreview);
  const workspaceListCollapsed = useUiStore((state) => state.workspaceListCollapsed);
  const workspacePreviewWidth = useUiStore((state) => state.workspacePreviewWidth);
  const lastChatSessionId = useUiStore((state) => state.lastChatSessionId);
  const setLastChatSession = useUiStore((state) => state.setLastChatSession);

  const showRightWorkspace = section === "chat";
  const settingsSection = searchParams.get("settings");

  useEffect(() => {
    if (section !== "knowledge-map") setConceptDetailId(null);
  }, [section, setConceptDetailId]);

  const refreshSettings = useCallback(async () => {
    try {
      const result = await api.settings();
      setSettings(result);
      return result;
    } catch {
      return null;
    }
  }, []);

  const scopedDataSeqRef = useRef(0);

  const loadScopedData = useCallback(async () => {
    const seq = ++scopedDataSeqRef.current;
    setReviewStatus("loading");
    setActivePracticeStatus("loading");
    await Promise.all([
      api.sessions()
        .then((next) => { if (seq === scopedDataSeqRef.current) setSessions(next); })
        .catch(() => undefined)
        .finally(() => { if (seq === scopedDataSeqRef.current) setLoadingSessions(false); }),
      // 读取失败不能当成「没有资料」：保留上一次的列表并标记不可用 —— 否则后端抖一下，
      // 老用户会被当成新用户弹出引导、资料范围也会被清空（2026-11-11 审查）。
      api.documents("material")
        .then((next) => {
          if (seq !== scopedDataSeqRef.current) return;
          setDocuments(next);
          setDocumentsUnavailable(false);
        })
        .catch(() => { if (seq === scopedDataSeqRef.current) setDocumentsUnavailable(true); }),
      api.reviewQueue()
        .then((next) => {
          if (seq !== scopedDataSeqRef.current) return;
          setReview(next);
          setReviewStatus("ready");
        })
        .catch(() => { if (seq === scopedDataSeqRef.current) setReviewStatus("error"); }),
      api.activePractice()
        .then((next) => {
          if (seq !== scopedDataSeqRef.current) return;
          setActivePractices(next.sessions);
          setActivePracticeStatus("ready");
        })
        .catch(() => { if (seq === scopedDataSeqRef.current) setActivePracticeStatus("error"); }),
    ]);
  }, []);

  const {
    state: backendState,
    attempt: reconnectAttempt,
    showBanner: showConnectionBanner,
    showManualRetry,
    reconnect: reconnectBackend,
  } = useBackendHealth(async () => {
    await refreshSettings();
    await loadScopedData();
  });

  const refreshSessions = useCallback(async () => {
    try {
      setSessions(await api.sessions());
    } finally {
      setLoadingSessions(false);
    }
  }, []);

  const previousSection = useRef(section);
  useEffect(() => {
    const returnedToChat = previousSection.current !== "chat" && section === "chat";
    previousSection.current = section;
    if (returnedToChat && activeLibrary) void loadScopedData();
  }, [activeLibrary, loadScopedData, section]);

  const goToLibrary = useCallback(() => navigate("/library"), [navigate]);
  const {
    state: importState,
    importRun,
    inputRef: documentImportInput,
    canRetry: documentImportCanRetry,
    importing: documentImporting,
    importDroppedFiles,
    retryFailedImports,
    dismissImportReport,
    importDuplicatesAsCopies,
    startDocumentImport,
    selectDocumentsForImport,
    discardPendingFiles,
    resetForLibrarySwitch,
  } = useDocumentImport({
    activeLibrary,
    openLibrarySetup,
    reloadScopedData: loadScopedData,
    onFinished: goToLibrary,
  });

  function cancelLibrarySetup() {
    if (librarySetup?.importCount) discardPendingFiles();
    closeLibrarySetup();
  }

  useEffect(() => {
    void Promise.all([refreshSettings(), api.libraries()])
      .then(async ([, registry]) => {
        setLibraries(registry.libraries);
        const remembered = localStorage.getItem("bobodan:library:active");
        const selected = registry.libraries.find((item) => item.library_id === remembered && item.available)
          || registry.libraries.find((item) => item.library_id === registry.active_library_id && item.available)
          || registry.libraries.find((item) => item.available)
          || null;
        setActiveLibraryId(selected?.library_id || null);
        setActiveLibrary(selected);
        if (selected) await loadScopedData();
        else {
          setSessions([]);
          setDocuments([]);
          setReview(null);
          setReviewStatus("ready");
          setActivePractices([]);
          setActivePracticeStatus("ready");
          setLoadingSessions(false);
        }
      })
      .catch(() => setLoadingSessions(false))
      .finally(() => setInitialDataLoaded(true));
  }, [loadScopedData, refreshSettings]);

  useEffect(() => {
    const onLibrariesChanged = () => {
      void api.libraries().then(async (registry) => {
        setLibraries(registry.libraries);
        const active = registry.libraries.find((item) => item.library_id === registry.active_library_id && item.available);
        if (active) {
          setActiveLibraryId(active.library_id);
          setActiveLibrary((prev) => {
            if (prev && prev.library_id !== active.library_id) {
              setLibrarySwitchRevision((n) => n + 1);
            }
            return active;
          });
          await loadScopedData();
        }
      }).catch(() => undefined);
    };
    window.addEventListener("bobodan:libraries-changed", onLibrariesChanged);
    return () => window.removeEventListener("bobodan:libraries-changed", onLibrariesChanged);
  }, [loadScopedData]);

  useAppearanceSync(settings);
  useReviewReminder({
    review,
    libraryId: activeLibrary?.library_id,
    libraryName: activeLibrary?.name,
  });

  useEffect(() => {
    if (!settings || localStorage.getItem("bobodan:preferences:migrated") === "1") return;
    const legacy = useUiStore.getState().learningProfile;
    const patch: Record<string, unknown> = {};
    if ((legacy.displayName && !settings.preferences.user.display_name) || (legacy.learningGoal && !settings.preferences.user.long_term_goal)) {
      patch.user = {
        ...(legacy.displayName ? { display_name: legacy.displayName } : {}),
        ...(legacy.learningGoal ? { long_term_goal: legacy.learningGoal } : {}),
      };
    }
    if (typeof legacy.memoryEnabled === "boolean" && settings.preferences.memory.enabled !== legacy.memoryEnabled) {
      patch.memory = { enabled: legacy.memoryEnabled };
    }
    if (!Object.keys(patch).length) {
      localStorage.setItem("bobodan:preferences:migrated", "1");
      return;
    }
    void api.patchPreferences(settings.preferences.revision, patch)
      .then(() => refreshSettings())
      .then(() => localStorage.setItem("bobodan:preferences:migrated", "1"))
      .catch(() => undefined);
  }, [refreshSettings, settings]);


  // Ctrl/Cmd+N (new chat) and Ctrl/Cmd+K (quick switcher palette).
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey) {
        const key = event.key.toLowerCase();
        if (key === "n") {
          event.preventDefault();
          setShortcutsOpen(false);
          setCommandPaletteOpen(false);
          navigate("/chat");
        } else if (key === "k") {
          event.preventDefault();
          setShortcutsOpen(false);
          setCommandPaletteOpen((open) => !open);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);

  function openSettings(section = "assistant") {
    setPreview("left", false);
    setPreview("right", false);
    const next = new URLSearchParams(searchParams);
    next.set("settings", section);
    setSearchParams(next, { replace: true });
  }

  function closeSettings() {
    const next = new URLSearchParams(searchParams);
    next.delete("settings");
    setSearchParams(next, { replace: true });
    requestAnimationFrame(() => settingsButtonRef.current?.focus());
  }


  useEffect(() => {
    if (!initialDataLoaded || !activeLibrary || documentsUnavailable || localStorage.getItem("bobodan:onboarding:v1") === "complete") return;
    if (sessions.length || documents.length) {
      localStorage.setItem("bobodan:onboarding:v1", "complete");
      return;
    }
    setOnboardingOpen(true);
  }, [activeLibrary, documents.length, documentsUnavailable, initialDataLoaded, sessions.length, setOnboardingOpen]);

  const resetAllLibraryScopedStores = useCallback(() => {
    scopedDataSeqRef.current += 1;
    resetForLibrarySwitch();
    resetChatUiState();
    useRagBackfillStore.getState().reset();
    useHandoffStore.getState().reset();
    useReaderTabsStore.getState().reset();
    try {
      for (let i = localStorage.length - 1; i >= 0; i -= 1) {
        const key = localStorage.key(i);
        if (key && key.startsWith("bobodan:draft-stash:")) localStorage.removeItem(key);
      }
    } catch {
      // ignore storage errors
    }
    setConceptDetailId(null);
    setKnowledgeContext(null);
    setSourceContext(null);
    setWorkspacePreview(null);
    setLastChatSession(null);
    clearDocumentScope();
  }, [clearDocumentScope, resetForLibrarySwitch, setConceptDetailId, setKnowledgeContext, setLastChatSession, setSourceContext, setWorkspacePreview]);

  async function createLibrary(name: string, parentPath: string) {
    const library = await api.createLibrary(name, parentPath);
    resetAllLibraryScopedStores();
    setActiveLibraryId(library.library_id);
    setActiveLibrary(library);
    setLibrarySwitchRevision((n) => n + 1);
    const registry = await api.libraries();
    setLibraries(registry.libraries);
    await loadScopedData();
    return library;
  }

  async function openExistingLibrary(path: string) {
    const library = await api.openLibrary(path);
    resetAllLibraryScopedStores();
    setActiveLibraryId(library.library_id);
    setActiveLibrary(library);
    setLibrarySwitchRevision((n) => n + 1);
    const registry = await api.libraries();
    setLibraries(registry.libraries);
    await loadScopedData();
  }

  async function previewLibraryMigration(path: string): Promise<LibraryMigrationPreview> {
    return api.previewLibraryMigration(path);
  }

  async function migrateLibrary(name: string, path: string) {
    const result = await api.migrateLibrary(path, name);
    resetAllLibraryScopedStores();
    setActiveLibraryId(result.library.library_id);
    setActiveLibrary(result.library);
    setLibrarySwitchRevision((n) => n + 1);
    const registry = await api.libraries();
    setLibraries(registry.libraries);
    navigate("/library");
    await loadScopedData();
  }

  async function switchLibrary(libraryId: string) {
    if (libraryId === activeLibrary?.library_id) return;
    const target = libraries.find((item) => item.library_id === libraryId);
    if (section === "chat") {
      const chatState = useChatUiStore.getState();
      if (chatState.sending || chatState.hasUnsentDraft || chatState.attachments.length > 0) {
        const confirmed = await confirm({
          title: `切换到「${target?.name || "目标资料库"}」？`,
          detail: chatState.sending
            ? "当前仍在生成回答，切换资料库会停止当前生成并开启目标资料库的新对话。"
            : "当前输入框还有未发送的内容或附件，切换资料库会放弃本条草稿并开启目标资料库的新对话。",
          confirmLabel: "切换并开启新对话",
          cancelLabel: "留在当前资料库",
        });
        if (!confirmed) return;
        if (chatState.sending) chatState.stopActiveRun?.();
        localStorage.removeItem("bobodan:draft:new");
        if (params.sessionId) localStorage.removeItem(`bobodan:draft:${params.sessionId}`);
      }
    }
    // W1 E1 + Wave C1：所有库级 store（导入、聊天、向量回填、交接、阅读标签、暂存草稿）统一复位防串库。
    resetAllLibraryScopedStores();
    setSessions([]);
    setDocuments([]);
    setLoadingSessions(true);
    const library = await api.activateLibrary(libraryId);
    setActiveLibraryId(library.library_id);
    setActiveLibrary(library);
    setLibrarySwitchRevision((n) => n + 1);
    setLibraries((current) => current.map((item) => ({
      ...item,
      active: item.library_id === library.library_id,
    })));
    if (section === "chat") {
      navigate("/chat");
    } else if (location.pathname.startsWith("/library/read/")) {
      navigate("/library");
    } else if (section === "practice" && location.pathname !== "/practice" && location.pathname !== "/practice/bank") {
      navigate("/practice");
    }
    await loadScopedData();
  }

  useEffect(() => {
    if (!initialDataLoaded || documents.length === 0) return;
    pruneDocumentScope(documents.map((document) => document.document_id));
  }, [documents, initialDataLoaded, pruneDocumentScope]);


  useEffect(() => {
    setSidebarOpen(false);
    setContextOpen(false);
    setPreview("left", false);
    setPreview("right", false);
  }, [location.pathname, setContextOpen, setPreview, setSidebarOpen]);

  useEffect(() => {
    if (!leftPreview && !rightPreview) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setPreview("left", false);
        setPreview("right", false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [leftPreview, rightPreview, setPreview]);

  const activeSession = useMemo(
    () => sessions.find((session) => session.chat_session_id === params.sessionId),
    [params.sessionId, sessions],
  );

  useEffect(() => {
    if (section === "chat" && params.sessionId) {
      setLastChatSession(params.sessionId, activeSession?.name || "");
      recordRecentSession(params.sessionId);
    }
  }, [activeSession?.name, params.sessionId, section, setLastChatSession]);

  const chatNavTarget = useMemo(() => {
    if (!lastChatSessionId) return "/chat";
    if (sessions.length > 0 && !sessions.some((session) => session.chat_session_id === lastChatSessionId)) {
      return "/chat";
    }
    return `/chat/${encodeURIComponent(lastChatSessionId)}`;
  }, [lastChatSessionId, sessions]);
  const meta = pageMeta[section] || pageMeta.chat;
  const title = activeSession?.name || meta[1];

  const { desktop, leftAutoCollapsed, rightAutoCollapsed, wideDesktop } = useLayoutTier();
  const leftOpen = leftSavedOpen && !leftAutoCollapsed;
  const rightOpen = showRightWorkspace && rightSavedOpen && !rightAutoCollapsed;

  // 面板已真实停靠展开时清掉悬停预览标志，避免 desktop-preview-scrim 残留遮挡点击。
  useEffect(() => {
    if (leftOpen && leftPreview) setPreview("left", false);
  }, [leftOpen, leftPreview, setPreview]);

  useEffect(() => {
    if ((rightOpen || !showRightWorkspace) && rightPreview) setPreview("right", false);
  }, [rightOpen, rightPreview, setPreview, showRightWorkspace]);

  const openRightPanel = useCallback(() => {
    if (!desktop) {
      setContextOpen(true);
    } else if (rightAutoCollapsed) {
      setPreview("right", true);
    } else {
      setPanelOpen("right", true);
    }
  }, [desktop, rightAutoCollapsed, setContextOpen, setPanelOpen, setPreview]);

  function openConceptDetail(conceptId: string) {
    setConceptDetailId(conceptId);
    setWorkspacePreview({ kind: "concept", conceptId });
    openRightPanel();
  }

  const openDocumentPreview = useCallback((source: SourceRef) => {
    if (!source.document_id) return;
    // Eliminate 4-column squeeze at 1440px: collapse the file tree list when opening inline citation preview.
    useUiStore.getState().setWorkspaceListCollapsed(true);
    setWorkspacePreview({
      kind: "document",
      documentId: source.document_id,
      title: source.title || "资料预览",
      chunkId: source.chunk_id || null,
      collection: source.collection === "wiki" ? "wiki" : "material",
      heading: source.heading || null,
      page: source.page || null,
      slide: source.slide || null,
    });
    openRightPanel();
  }, [openRightPanel, setWorkspacePreview]);

  const openNotePreview = useCallback((noteId: string, note?: PersonalKnowledgeItem | null) => {
    setWorkspacePreview({ kind: "note", noteId, note: note || null });
    openRightPanel();
  }, [openRightPanel, setWorkspacePreview]);

  const showKnowledgeContext = useCallback((context: KnowledgeContext) => {
    setKnowledgeContext(context);
    setWorkspaceTab("evidence");
    if (!wideDesktop) setWorkspacePreview(null);
    openRightPanel();
  }, [openRightPanel, setKnowledgeContext, setWorkspacePreview, setWorkspaceTab, wideDesktop]);

  // 流式/恢复时只记录上下文，不自动打开面板（P5G 体验整改：卡片不自动弹面板）
  const receiveKnowledgeContext = useCallback((context: KnowledgeContext) => {
    setKnowledgeContext(context);
  }, [setKnowledgeContext]);

  const clearKnowledgeContext = useCallback(() => setKnowledgeContext(null), [setKnowledgeContext]);

  function showSourceContext(attribution: Attribution) {
    setSourceContext(attribution);
    setConceptDetailId(null);
    setWorkspaceTab("evidence");
    if (!wideDesktop) setWorkspacePreview(null);
    openRightPanel();
  }

  function schedulePreview(side: "left" | "right", open: boolean) {
    if (!desktop) return;
    if (side === "left" && leftOpen) return;
    if (side === "right" && (rightOpen || !showRightWorkspace)) return;
    if (previewTimer.current !== null) window.clearTimeout(previewTimer.current);
    previewTimer.current = window.setTimeout(() => setPreview(side, open), 200);
  }

  function togglePanel(side: "left" | "right") {
    const autoCollapsed = side === "left" ? leftAutoCollapsed : rightAutoCollapsed;
    if (autoCollapsed) {
      togglePreview(side);
      return;
    }
    setPanelOpen(side, !(side === "left" ? leftSavedOpen : rightSavedOpen));
  }

  const selectedDocuments = useMemo(
    () => documents.filter((document) => selectedDocumentIds.includes(document.document_id)),
    [documents, selectedDocumentIds],
  );

  // Outlet context 必须引用稳定：它每次是新对象，当前页面就整页重渲染（2026-11-11 审查：
  // 以前窗口每拉动 1px、每次心跳都会这样）。事件回调走 useStableCallback，数据进 useMemo 依赖。
  const stableShowKnowledgeContext = useStableCallback(showKnowledgeContext);
  const stableOpenConceptDetail = useStableCallback(openConceptDetail);
  const stableCloseConceptDetail = useStableCallback(() => setConceptDetailId(null));
  const stableShowSourceContext = useStableCallback(showSourceContext);
  const stableCreateLibrary = useStableCallback(createLibrary);
  const stableSwitchLibrary = useStableCallback(switchLibrary);
  const stableCancelImport = useStableCallback(() => void importRun.cancel());
  const importProgress = importRun.progress;
  const outletContext = useMemo<AppOutletContext>(() => ({
    sessions,
    settings,
    review,
    reviewStatus,
    activePractices,
    activePracticeStatus,
    reloadLearningState: loadScopedData,
    refreshSettings,
    refreshSessions,
    openContext: openRightPanel,
    conceptDetailId,
    openConceptDetail: stableOpenConceptDetail,
    closeConceptDetail: stableCloseConceptDetail,
    showKnowledgeContext: stableShowKnowledgeContext,
    receiveKnowledgeContext,
    clearKnowledgeContext,
    showSourceContext: stableShowSourceContext,
    openDocumentPreview,
    openNotePreview,
    documents,
    documentsUnavailable,
    selectedDocumentIds,
    selectedDocuments,
    toggleDocumentScope,
    setDocumentScope,
    clearDocumentScope,
    libraries,
    activeLibrary,
    openLibrarySetup,
    createLibrary: stableCreateLibrary,
    switchLibrary: stableSwitchLibrary,
    startDocumentImport: startDocumentImport,
    documentImporting: documentImporting,
    documentImportProgress: importProgress,
    documentImportErrorCode: importState.errorCode,
    cancelDocumentImport: stableCancelImport,
    documentImportNotice: importState.notice,
    documentImportError: importState.error,
    documentImportDuplicateCount: importState.duplicateCount,
    importDuplicatesAsCopies: importDuplicatesAsCopies,
    documentImportVersion: importState.version,
    importDroppedFiles: importDroppedFiles,
    documentImportResults: importState.results,
    documentImportCanRetry: documentImportCanRetry,
    retryFailedImports: retryFailedImports,
    dismissImportReport: dismissImportReport,
    libraryReady: initialDataLoaded,
  }), [
    sessions, settings, review, reviewStatus, activePractices, activePracticeStatus,
    loadScopedData, refreshSettings, refreshSessions, openRightPanel, conceptDetailId,
    stableOpenConceptDetail, stableCloseConceptDetail, stableShowKnowledgeContext, receiveKnowledgeContext,
    clearKnowledgeContext, stableShowSourceContext, openDocumentPreview, openNotePreview, documents, documentsUnavailable, selectedDocumentIds,
    selectedDocuments, toggleDocumentScope, setDocumentScope, clearDocumentScope, libraries, activeLibrary,
    openLibrarySetup, stableCreateLibrary, stableSwitchLibrary, startDocumentImport,
    documentImporting, importProgress, importState, stableCancelImport,
    importDuplicatesAsCopies, importDroppedFiles, documentImportCanRetry,
    retryFailedImports, dismissImportReport, initialDataLoaded,
  ]);

  const contextPanelView = {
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
    documentImportVersion: importState.version,
    documentImporting,
    selectedDocumentIds,
    toggleDocumentScope,
    setDocumentScope,
    clearDocumentScope,
    startDocumentImport,
    importDroppedFiles,
    reloadScopedData: loadScopedData,
    knowledgeContext,
    sourceContext,
    openMapForConcept: (conceptId: string) => navigate("/knowledge-map", { state: { focusConceptId: conceptId } }),
  };

  const hasWorkspacePreview = showRightWorkspace && workspacePreview !== null;
  const dualWorkspace = wideDesktop && hasWorkspacePreview && !workspaceListCollapsed;
  const leftUsedPx = leftOpen ? 252 : 0;
  const contextWidthCss = !hasWorkspacePreview
    ? "var(--context)"
    : dualWorkspace
      ? `min(${220 + workspacePreviewWidth}px, calc(100vw - ${leftUsedPx}px - 480px))`
      : `min(${workspacePreviewWidth}px, calc(100vw - ${leftUsedPx}px - 420px))`;
  const shellStyle = showRightWorkspace
    ? ({ "--context-active": contextWidthCss } as React.CSSProperties)
    : undefined;

  return (
    <div
      style={shellStyle}
      className={`app-shell ${leftOpen ? "" : "left-collapsed"} ${rightOpen ? "" : "right-collapsed"} ${leftPreview ? "left-preview" : ""} ${showRightWorkspace && rightPreview ? "right-preview" : ""}`}
    >
      <aside className={`sidebar ${sidebarOpen ? "open" : ""}`} aria-label="主导航" onMouseEnter={() => schedulePreview("left", true)} onMouseLeave={() => schedulePreview("left", false)}>
        <div className="brand-row">
          <img
            src="/assets/brand/avatar/bobodan-avatar-64.png"
            srcSet="/assets/brand/avatar/bobodan-avatar-64.png 1x, /assets/brand/avatar/bobodan-avatar-128.png 2x"
            width="42"
            height="42"
            alt=""
          />
          <div><strong>Bobodan</strong><span>Where study takes root</span></div>
          <IconButton label="收起导航" className="mobile-only" onClick={() => setSidebarOpen(false)}><ChevronLeft size={18} /></IconButton>
        </div>
        <button className="new-chat-button" onClick={() => { setLastChatSession(null); navigate("/chat"); }}><span><IconBox><Plus size={18} /></IconBox>新对话</span><kbd>Ctrl N</kbd></button>
        <nav className="primary-nav">
          {navItems.map(({ to, label, icon: Icon }) => {
            const target = to === "/chat" ? chatNavTarget : to;
            return (
              <NavLink to={target} key={to} className={({ isActive }) => (isActive || (to === "/chat" && section === "chat")) ? "nav-item active" : "nav-item"}>
                <IconBox><Icon size={18} /></IconBox><span>{label}</span>
              </NavLink>
            );
          })}
        </nav>
        <SessionRail
          sessions={sessions}
          loading={loadingSessions}
          activeSessionId={params.sessionId}
          refreshSessions={refreshSessions}
        />
        <div className="profile-row">
          <ProjectSwitcher
            variant="sidebar"
            libraries={libraries}
            activeLibrary={activeLibrary}
            subtitle={settings?.default_provider || "等待连接 AI"}
            onSwitch={switchLibrary}
            onOpenSetup={openLibrarySetup}
          />
          <IconButton label="键盘快捷键" title="键盘快捷键（?）" onClick={() => setShortcutsOpen(true)}><Keyboard size={17} /></IconButton>
          <button ref={settingsButtonRef} className="icon-button" aria-label="打开设置" title="打开设置" onClick={() => openSettings()}><Settings size={17} /></button>
        </div>
      </aside>

      <main className="main-column">
        <header className="topbar">
          <IconButton label="打开导航" className="menu-button" onClick={() => setSidebarOpen(true)}><Menu size={18} /></IconButton>
          <IconButton label={leftOpen ? "收起左栏" : "展开左栏"} className="panel-toggle desktop-panel-toggle" onClick={() => togglePanel("left")}><PanelLeft size={18} /></IconButton>
          <div className="topbar-title"><span>{meta[0]}</span><h1>{title}</h1></div>
          <button
            type="button"
            className="topbar-pill-button topbar-command-pill"
            aria-label="快速切换（Ctrl+K）"
            title="快速切换对话、资料与动作（Ctrl+K）"
            onClick={() => setCommandPaletteOpen(true)}
          >
            <Search size={14} />
            <span>快速切换</span>
            <kbd>Ctrl K</kbd>
          </button>
          {showRightWorkspace && (
            <>
              <button
                type="button"
                className={`topbar-pill-button panel-toggle desktop-panel-toggle${(rightOpen || rightPreview) ? " active" : ""}`}
                aria-label={(rightOpen || rightPreview) ? "收起资料库工作台" : "展开资料库工作台"}
                title={(rightOpen || rightPreview) ? "收起资料库工作台（文件、笔记与本轮依据）" : "打开资料库工作台（文件、笔记与本轮依据）"}
                onClick={() => togglePanel("right")}
              >
                <PanelRight size={15} />
                <span>工作台</span>
              </button>
              <IconButton label="打开资料库工作台" className="context-button" onClick={() => setContextOpen(true)}><PanelRight size={18} /></IconButton>
            </>
          )}
        </header>
        <Suspense fallback={<LoadingState label="正在打开页面…" />}>
          <Outlet key={librarySwitchRevision} context={outletContext} />
        </Suspense>
      </main>
      {showRightWorkspace && (
        <Suspense fallback={null}>
          <ContextPanel view={contextPanelView} />
        </Suspense>
      )}
      {!leftOpen && <div className="panel-hover-edge left" onMouseEnter={() => schedulePreview("left", true)} onMouseLeave={() => schedulePreview("left", false)} />}

      <nav className="mobile-nav" aria-label="移动端主导航">
        {navItems.map(({ to, label, icon: Icon }) => {
          const target = to === "/chat" ? chatNavTarget : to;
          return <NavLink to={target} key={to} className={({ isActive }) => (isActive || (to === "/chat" && section === "chat")) ? "active" : ""}><Icon size={18} /><span>{label}</span></NavLink>;
        })}
      </nav>
      {(sidebarOpen || contextOpen) && <button className="scrim" aria-label="关闭浮层" onClick={() => { setSidebarOpen(false); setContextOpen(false); }} />}
      {desktop && ((leftPreview && !leftOpen) || (showRightWorkspace && rightPreview && !rightOpen)) && (
        <button
          type="button"
          className="desktop-preview-scrim"
          aria-label="收起侧边浮层"
          onClick={() => { setPreview("left", false); setPreview("right", false); }}
        />
      )}
      <Suspense fallback={null}>
        {onboardingOpen && <OnboardingDialog
          settings={settings}
          documents={documents}
          selectedDocumentIds={selectedDocumentIds}
          onToggleDocument={toggleDocumentScope}
          onSkip={() => {
            localStorage.setItem("bobodan:onboarding:v1", "complete");
            setOnboardingOpen(false);
          }}
          onComplete={(profile) => {
            localStorage.setItem("bobodan:onboarding:v1", "complete");
            setLearningProfile(profile);
            if (settings) {
              void api.patchPreferences(settings.preferences.revision, {
                user: { display_name: profile.displayName, long_term_goal: profile.learningGoal },
                memory: { enabled: profile.memoryEnabled },
                search: { permission: profile.webEnabled ? "auto" : "ask" },
              }).then(() => refreshSettings()).catch((reason: Error) => notifyError(toErrorMessage(reason, "首次配置没有保存成功，请到设置里检查。")));
            }
            setOnboardingOpen(false);
          }}
        />}
        {librarySetup && <LibrarySetupDialog
          onClose={cancelLibrarySetup}
          onComplete={closeLibrarySetup}
          onCreate={async (name, parentPath) => { await createLibrary(name, parentPath); }}
          onOpen={openExistingLibrary}
          onPreviewMigration={previewLibraryMigration}
          onMigrate={migrateLibrary}
          initialMode={librarySetup.initialMode}
          importCount={librarySetup.importCount}
        />}
        {settingsSection && settings && <SettingsDialog
          settings={settings}
          activeLibrary={activeLibrary}
          section={settingsSection}
          onSectionChange={(nextSection) => openSettings(nextSection)}
          onClose={closeSettings}
          onSettingsChange={setSettings}
        />}
        {settingsSection && initialDataLoaded && !settings && <SettingsUnavailableDialog
          reconnecting={backendState === "reconnecting"}
          onRetry={() => void reconnectBackend()}
          onClose={closeSettings}
        />}
        {commandPaletteOpen && <CommandPalette
          sessions={sessions}
          documents={documents}
          activeSessionId={params.sessionId}
          onNavigate={(path) => navigate(path)}
          onNewChat={() => { setLastChatSession(null); navigate("/chat"); }}
          onOpenSettings={() => openSettings()}
          onClose={() => setCommandPaletteOpen(false)}
        />}
        {shortcutsOpen && <ShortcutsDialog onClose={() => setShortcutsOpen(false)} />}
      </Suspense>
      <input ref={documentImportInput} className="visually-hidden" type="file" multiple accept=".md,.txt,.pdf,.docx,.pptx" onChange={(event) => void selectDocumentsForImport(event)} />
      {backendState !== "connected" && showConnectionBanner && <div className={`connection-bar ${backendState}`} role="status">
        <span>{backendState === "reconnecting" ? "正在重新连接 Bobodan…" : `Bobodan 后端已断开${reconnectAttempt ? `，已重试 ${reconnectAttempt} 次` : ""}`}</span>
        {showManualRetry && <button type="button" onClick={() => void reconnectBackend()}>重新连接</button>}
      </div>}
      {confirmElement}
      <NoticeCenter />
    </div>
  );
}
