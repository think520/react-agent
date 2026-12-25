import { documentKindLabel, readerLocation } from "../lib/documentLinks";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type ClipboardEvent, type DragEvent } from "react";
import { ArrowUp, BookmarkPlus, CircleAlert, Command, ExternalLink, FileText, Globe2, ImagePlus, Library, MessageCircle, NotebookPen, Plus, ScanText, Square, Sparkles, X } from "lucide-react";
import { useLocation, useNavigate, useOutletContext, useParams } from "react-router-dom";

import { createChatActions } from "./chat/chatActions";

import type { AppOutletContext } from "../components/AppShell";
import { IconButton, LoadingState } from "../components/common";
import { ModelSelect } from "../components/ModelSelect";
import { DropdownSelect } from "../components/DropdownSelect";
import { ProjectSwitcher } from "../components/ProjectSwitcher";
import { AskUserCard } from "../components/artifacts/AskUserCard";
import {} from "../components/RetrievalDegradedNotice";
import { KnowledgeContextCard } from "../components/artifacts/KnowledgeContextCard";
import { MemoryConfirmationCard } from "../components/artifacts/MemoryConfirmationCard";
import { PracticeReadyCard } from "../components/artifacts/PracticeReadyCard";
import { SettingsChangeCard } from "../components/artifacts/SettingsChangeCard";
import { WebCandidatesCard } from "../components/artifacts/WebCandidatesCard";
import { WebConsentCard } from "../components/artifacts/WebConsentCard";
import { WebEvidenceCard } from "../components/artifacts/WebEvidenceCard";
import {} from "../components/ProcessFoldBlock";
import { useChatStream } from "../hooks/useChatStream";
import { useStickyBottomScroll } from "../hooks/useStickyBottomScroll";
import {} from "../ui";
import { api } from "../lib/api";
import { errorCodeOf, errorHint, userMessageFor } from "../lib/errorHints";
import {} from "../lib/commandRouter";
import {} from "../lib/errors";
import { MENTION_TABS, parseMentionDraft, type MentionTab } from "../lib/mention";
import {} from "../lib/settingsIntent";
import { useHandoffStore } from "../stores/handoffStore";
import { isOcrCapableFile, MAX_CHAT_ATTACHMENTS, prepareChatAttachment } from "../lib/chatAttachments";
import {
  setAttachments, setHasUnsentDraft, setMentionDismissed, setMentionIndex, setMentionTab, setPaletteDismissed, setPaletteIndex,
  setReferences, setStopActiveRun, setWebOnce, setInlineError, useChatUiStore,
} from "../stores/chatStore";
import { notifyError, notifyInfo } from "../stores/noticeStore";
import { useUiStore } from "../stores/uiStore";
import type { ChatArtifact, ChatAttachment, KnowledgeContextArtifact, OcrCapabilityStatus, PersonalKnowledgeItem, QuestionBankItem, SourceRef } from "../types";

const LazyDocumentReader = lazy(() =>
  import("../components/DocumentReader").then((module) => ({ default: module.DocumentReader })),
);

import { initialDraft } from "./chat/chatPrimitives";
import { ChatTranscript } from "../components/chat/ChatTranscript";
import { ChatWelcome } from "../components/chat/ChatWelcome";
import type { WelcomePrimaryAction } from "../lib/welcomeAction";
import type { SlashItem } from "./chat/chatPrimitives";
import { WEB_COMMANDS } from "./chat/chatPrimitives";
import { useCompositionGuard, isImeKeyEvent } from "../lib/ime";

export function ChatPage() {
  const { sessionId } = useParams();
  const navigate = useNavigate();
  const {
    refreshSessions,
    refreshSettings,
    sessions,
    settings,
    documents,
    documentsUnavailable,
    review,
    reviewStatus,
    activePractices,
    activePracticeStatus,
    reloadLearningState,
    selectedDocumentIds,
    selectedDocuments,
    openContext,
    openConceptDetail,
    showKnowledgeContext,
    receiveKnowledgeContext,
    clearKnowledgeContext,
    showSourceContext,
    clearDocumentScope,
    libraries,
    activeLibrary,
    switchLibrary,
    openLibrarySetup,
    startDocumentImport,
    documentImporting,
    libraryReady,
  } = useOutletContext<AppOutletContext>();
  // showKnowledgeContext changes identity when the viewport crosses the 768px
  // breakpoint (it closes over `desktop`). Keep the latest references in refs
  // (refreshed in an effect, since refs may not be written during render) so
  // the session-loading effect below does not re-run on window resize and
  // clobber an in-flight streaming response with a stale session snapshot.
  const showKnowledgeContextRef = useRef(showKnowledgeContext);
  const receiveKnowledgeContextRef = useRef(receiveKnowledgeContext);
  const clearKnowledgeContextRef = useRef(clearKnowledgeContext);
  const settingsRef = useRef(settings);
  useEffect(() => {
    showKnowledgeContextRef.current = showKnowledgeContext;
    receiveKnowledgeContextRef.current = receiveKnowledgeContext;
    clearKnowledgeContextRef.current = clearKnowledgeContext;
  }, [showKnowledgeContext, receiveKnowledgeContext, clearKnowledgeContext]);
  useEffect(() => {
    settingsRef.current = settings;
  }, [settings]);
  const {
    messages,
    setMessages,
    reconcileSnapshot,
    lastWireAt,
    markWireActivity,
    status,
    setStatus,
    brandState,
    setBrandState,
    handleStreamEvent,
    settleLastMessage,
    truncated,
    clearTruncated,
  } = useChatStream();
  const ime = useCompositionGuard();
  // 流式刚结束时 URL 会从 /chat 变成 /chat/:id；此时消息已在本地，不要再闪 loading。
  const [draft, setDraft] = useState(() => initialDraft(sessionId, true));
  const [loading, setLoading] = useState(Boolean(sessionId));
  // 流式结束会把 /chat 写成 /chat/:id。只有这一次导航是「会话刚创建」，
  // 消息已在本地 —— 别的会话切换必须照常进 loading，否则会先露出上一个会话的内容。
  const location = useLocation();
  const justCreatedRef = useRef(false);
  useEffect(() => {
    justCreatedRef.current = Boolean((location.state as { chatSessionJustCreated?: boolean } | null)?.chatSessionJustCreated);
  }, [location.state]);
  const sending = useChatUiStore((state) => state.sending);
  const practiceStarting = useChatUiStore((state) => state.practiceStarting);
  const error = useChatUiStore((state) => state.inlineError);
  // E1: operation failures are reported to the app-level surface so they stay
  // visible even when the card, dialog or panel that triggered them is gone.
  // `error` (above) keeps only page-level failures: session load and stream fail.
  const setError = (message: string) => notifyError(message);
  const paletteIndex = useChatUiStore((state) => state.paletteIndex);
  const paletteDismissed = useChatUiStore((state) => state.paletteDismissed);
  // P5G.4：`provider::model` 完整引用（模型级选择）
  const [selectedProvider, setSelectedProvider] = useState(() => useUiStore.getState().newSessionProvider || "");

  /** 把 provider 名（或 `provider::model`）补齐为完整引用。 */
  const resolveModelRef = useCallback((ref: string): string => {
    if (!ref) return "";
    const [provider, model] = ref.split("::");
    if (model) return ref;
    const found = settingsRef.current?.providers.find((item) => item.name === provider);
    return found?.model ? `${provider}::${found.model}` : ref;
  }, []);

  function sessionRef(session: { provider_name?: string | null; model_name?: string | null }): string {
    if (!session.provider_name) return "";
    return session.model_name ? `${session.provider_name}::${session.model_name}` : session.provider_name;
  }
  const references = useChatUiStore((state) => state.references);
  const attachments = useChatUiStore((state) => state.attachments);
  const webOnce = useChatUiStore((state) => state.webOnce);
  const [attachmentBusy, setAttachmentBusy] = useState(false);
  const [pendingOcrTarget, setPendingOcrTarget] = useState<{
    file: File;
    filename: string;
    replaceAttachmentIndex?: number;
  } | null>(null);
  const [chatOcrCapability, setChatOcrCapability] = useState<OcrCapabilityStatus | null>(null);
  const [chatOcrChecking, setChatOcrChecking] = useState(false);
  const [chatOcrRunning, setChatOcrRunning] = useState(false);
  const [chatOcrError, setChatOcrError] = useState("");
  const [composerDragging, setComposerDragging] = useState(false);
  const [addMenuOpen, setAddMenuOpen] = useState(false);
  const [previewCitation, setPreviewCitation] = useState<SourceRef | null>(null);
  const [previewWidth, setPreviewWidth] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem("bobodan:chat-split-width"));
      return Number.isFinite(saved) && saved >= 320 && saved <= 680 ? saved : 440;
    } catch {
      return 440;
    }
  });
  const [stopping, setStopping] = useState(false);
  const [streamSlow, setStreamSlow] = useState(false);
  const sendGuardUntilRef = useRef(0);
  const [stashedDrafts, setStashedDrafts] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(`bobodan:draft-stash:${sessionId || "new"}`);
      const parsed = raw ? (JSON.parse(raw) as unknown) : [];
      return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
    } catch {
      return [];
    }
  });
  const previewScrollRef = useRef<HTMLDivElement>(null);
  const attachmentInputRef = useRef<HTMLInputElement>(null);
  const addMenuRef = useRef<HTMLDivElement>(null);
  const strictDocumentScope = useUiStore((state) => state.strictDocumentScope);
  const toggleStrictDocumentScope = useUiStore((state) => state.toggleStrictDocumentScope);
  const webSelections = useChatUiStore((state) => state.webSelections);
  const [referenceDocuments, setReferenceDocuments] = useState(documents);
  const [referenceNotes, setReferenceNotes] = useState<PersonalKnowledgeItem[]>([]);
  const [referenceMistakes, setReferenceMistakes] = useState<QuestionBankItem[]>([]);
  const mentionObjectsLoadedRef = useRef<string | null>(null);
  const mentionTab = useChatUiStore((state) => state.mentionTab);
  const mentionIndex = useChatUiStore((state) => state.mentionIndex);
  const mentionDismissed = useChatUiStore((state) => state.mentionDismissed);
  const { ref: scrollRef, pinToBottom } = useStickyBottomScroll<HTMLDivElement>([messages, status]);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  // P0-1: the run lives on the server now, so stopping it needs its stream id.
  const streamIdRef = useRef<string | null>(null);
  const sessionIdRef = useRef(sessionId);
  const leaveChatRef = useRef(false);

  useEffect(() => {
    let cancelled = false;
    const defaultProvider = settingsRef.current?.default_provider || "";
    setDraft(initialDraft(sessionId));
    setError("");
    useUiStore.getState().setSourceContext(null);
    if (!sessionId) {
      setMessages([]);
      setReferences([]);
      clearKnowledgeContextRef.current();
      setSelectedProvider(resolveModelRef(useUiStore.getState().newSessionProvider || defaultProvider));
      setLoading(false);
      return;
    }
    if (justCreatedRef.current) {
      // 刚完成流式：消息已在本地，不闪 loading，也不再重复拉一次。
      setLoading(false);
      return;
    }
    const requestedAt = Date.now();
    setLoading(true);
    void api.session(sessionId)
      .then((session) => {
        if (cancelled) return;
        reconcileSnapshot(session.messages, requestedAt, false);
        setReferences([]);
        setSelectedProvider(resolveModelRef(sessionRef(session) || defaultProvider));
        const latestKnowledgeContext = session.messages
          .flatMap((message) => message.artifacts || [])
          .filter((artifact): artifact is KnowledgeContextArtifact => artifact.type === "knowledge_context")
          .at(-1);
        if (latestKnowledgeContext) receiveKnowledgeContextRef.current(latestKnowledgeContext.context);
        else clearKnowledgeContextRef.current();
      })
      .catch((reason: Error) => {
        if (cancelled) return;
        // 会话打不开时说清下一步（不存在 / 文件损坏 / 有歧义各有说法），不只显示后端原文。
        const hint = errorHint(errorCodeOf(reason));
        setInlineError(hint || reason.message);
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [sessionId, setMessages, reconcileSnapshot, resolveModelRef]);

  useEffect(() => {
    const resolved = resolveModelRef(selectedProvider || settings?.default_provider || "");
    if (resolved && resolved !== selectedProvider) setSelectedProvider(resolved);
  }, [selectedProvider, settings, resolveModelRef]);

  useEffect(() => {
    if (!activeLibrary) {
      setReferenceDocuments([]);
      setReferenceNotes([]);
      setReferenceMistakes([]);
      mentionObjectsLoadedRef.current = null;
      return;
    }
    mentionObjectsLoadedRef.current = null;
    void api.documents("all").then(setReferenceDocuments).catch(() => setReferenceDocuments(documents));
  }, [activeLibrary, documents]);

  useEffect(() => {
    localStorage.setItem(`bobodan:draft:${sessionId || "new"}`, draft);
    setHasUnsentDraft(draft.trim().length > 0);
  }, [draft, sessionId]);

  useEffect(() => () => {
    setHasUnsentDraft(false);
    setStopActiveRun(null);
  }, []);

  useEffect(() => {
    try {
      const raw = localStorage.getItem(`bobodan:draft-stash:${sessionId || "new"}`);
      const parsed = raw ? (JSON.parse(raw) as unknown) : [];
      setStashedDrafts(Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : []);
    } catch {
      setStashedDrafts([]);
    }
  }, [sessionId]);

  useEffect(() => {
    try {
      const key = `bobodan:draft-stash:${sessionId || "new"}`;
      if (stashedDrafts.length) localStorage.setItem(key, JSON.stringify(stashedDrafts));
      else localStorage.removeItem(key);
    } catch {
      // ignore storage errors
    }
  }, [stashedDrafts, sessionId]);

  // Alma uxCheckStreamLiveness: surface a gentle notice if no wire event arrives for 25s while streaming.
  useEffect(() => {
    if (!sending) {
      setStreamSlow(false);
      setStopping(false);
      return;
    }
    setStreamSlow(false);
    const timer = window.setTimeout(() => setStreamSlow(true), 25_000);
    return () => window.clearTimeout(timer);
  }, [sending, lastWireAt]);

  function stashOrPopDraft() {
    const trimmed = draft.trim();
    if (trimmed) {
      setStashedDrafts((current) => [trimmed, ...current.filter((item) => item !== trimmed)].slice(0, 8));
      setDraft("");
      notifyInfo("已暂存草稿（Ctrl+Shift+S 可随时取回）");
      return;
    }
    if (stashedDrafts.length > 0) {
      const [head, ...rest] = stashedDrafts;
      setDraft(head);
      setStashedDrafts(rest);
      inputRef.current?.focus();
    }
  }

  const stopGeneration = useCallback(() => {
    if (!sending || stopping) return;
    setStopping(true);
    // Alma ux1StopGuard: 500ms mouse-click cooldown on the morphing Stop -> Send button.
    sendGuardUntilRef.current = Date.now() + 500;
    const id = streamIdRef.current;
    abortRef.current?.abort();
    if (id) {
      void api.cancelRun(id).catch(() => {
        window.setTimeout(() => {
          void api.cancelRun(id).catch(() => {
            notifyError("未能确认后端停止状态，如刷新后仍在运行请重试。");
          });
        }, 300);
      });
    }
  }, [sending, stopping]);

  const markNaturalFinishCooldown = useCallback(() => {
    // Alma ux1NaturalGuard: 350ms mouse cooldown after natural completion so accidental Stop click won't fire Send.
    sendGuardUntilRef.current = Math.max(sendGuardUntilRef.current, Date.now() + 350);
  }, []);

  useEffect(() => {
    setStopActiveRun(stopGeneration);
  }, [stopGeneration]);

  function startPreviewResize(event: React.MouseEvent<HTMLDivElement>) {
    event.preventDefault();
    const pageEl = event.currentTarget.closest(".chat-page") as HTMLElement | null;
    const available = pageEl?.clientWidth || 1000;
    const maxAllowed = Math.max(320, Math.min(640, available - 420));
    const startX = event.clientX;
    const startWidth = Math.min(previewWidth, maxAllowed);
    const onMove = (moveEvent: MouseEvent) => {
      const next = Math.max(320, Math.min(maxAllowed, startWidth + (startX - moveEvent.clientX)));
      setPreviewWidth(next);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  }

  useEffect(() => {
    try {
      localStorage.setItem("bobodan:chat-split-width", String(previewWidth));
    } catch {
      // ignore storage errors
    }
  }, [previewWidth]);

  useEffect(() => {
    setPreviewCitation(null);
  }, [sessionId]);

  useEffect(() => {
    if (!previewCitation) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setPreviewCitation(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [previewCitation]);

  useEffect(() => {
    sessionIdRef.current = sessionId;
  }, [sessionId]);

  const {
    resolveWebConsent,
    toggleWebCandidate,
    applyWebCandidates,
    applyPrompt,
    preparePractice,
    startPreparedPractice,
    retryMessage,
    changeProvider,
    changeAnswerDepth,
    resolveSettingsChange,
    skipInteraction,
    resolveInteraction,
    resolveMemoryProposal,
    removeReference,
    openReference,
    send,
  // 误报：这里只是把 ref 对象转交给纯工厂（函数体内才读 .current），render 期并不访问 ref。
  // eslint-disable-next-line react-hooks/refs -- factory only stores the refs; .current is read inside handlers
  } = createChatActions({
    messages,
    setMessages,
    reconcileSnapshot,
    markWireActivity,
    onNaturalFinish: markNaturalFinishCooldown,
    status,
    setStatus,
    brandState,
    setBrandState,
    handleStreamEvent,
    settleLastMessage,
    truncated,
    clearTruncated,
    settings,
    sessionId,
    navigate,
    documents,
    selectedDocumentIds,
    referenceDocuments,
    inputRef,
    abortRef,
    streamIdRef,
    sessionIdRef,
    leaveChatRef,
    startDocumentImport,
    documentImporting,
    openLibrarySetup,
    clearDocumentScope,
    selectedDocuments,
    resolveModelRef,
    sessionRef,
    setSelectedProvider,
    setDraft,
    draft,
    sending,
    webOnce,
    libraryReady,
    activeLibrary,
    pinToBottom,
    references,
    attachments,
    webSelections,
    refreshSessions,
    refreshSettings,
    receiveKnowledgeContext,
    selectedProvider,
    strictDocumentScope,
  });

  const activeProviderName = selectedProvider.split("::")[0] || selectedProvider;
  const activeModelId = selectedProvider.includes("::") ? selectedProvider.split("::", 2)[1] : "";
  const activeProvider = settings?.providers.find((provider) => provider.name === activeProviderName);
  const activeModelMeta = activeProvider?.models?.find((model) => model.id === (activeModelId || activeProvider.model));
  const activeModelSupportsVision = activeModelMeta?.supports_vision ?? activeProvider?.supports_vision;
  const activeModelLabel = activeModelMeta?.name || activeModelId || activeProvider?.model || activeProviderName || "当前模型";
  const visionModelOptions = useMemo(() => {
    const out: Array<{ ref: string; label: string }> = [];
    for (const provider of settings?.providers || []) {
      if (!provider.configured) continue;
      const models = provider.models?.length
        ? provider.models
        : (provider.model ? [{ id: provider.model, name: provider.model, supports_vision: provider.supports_vision }] : []);
      for (const model of models) {
        if ((model.kind || "chat") !== "chat") continue;
        if (model.supports_vision === true) {
          out.push({
            ref: `${provider.name}::${model.id}`,
            label: `${model.name || model.id}（${provider.name}）`,
          });
        }
      }
    }
    return out;
  }, [settings?.providers]);
  const firstImageAttachmentIndex = attachments.findIndex((item) => item.type === "image");
  const showVisionGuardrail = firstImageAttachmentIndex >= 0 && activeModelSupportsVision === false;
  const slashItems = useMemo<SlashItem[]>(() => [
    ...WEB_COMMANDS,
    ...(settings?.skills || []).filter((skill) => skill.enabled).map((skill) => ({
      value: `/skill ${skill.name} `,
      label: `/skill ${skill.name}`,
      description: skill.description,
      kind: "skill" as const,
    })),
  ], [settings?.skills]);
  const slashQuery = draft.startsWith("/") ? draft.toLocaleLowerCase() : "";
  const filteredSlashItems = slashQuery
    ? slashItems.filter((item) => `${item.label} ${item.description}`.toLocaleLowerCase().includes(slashQuery.slice(1)))
    : [];
  const paletteOpen = !paletteDismissed && filteredSlashItems.length > 0;

  const mention = parseMentionDraft(draft);
  const mentionActive = Boolean(mention);
  const rawMentionQuery = mention?.raw || "";
  const mentionQuery = mention?.query || "";
  const effectiveMentionTab: MentionTab = mention?.forcedTab || mentionTab;

  // Lazy-load personal notes & wrong questions when the @ mention palette opens in the active library.
  useEffect(() => {
    if (!mentionActive || !activeLibrary) return;
    if (mentionObjectsLoadedRef.current === activeLibrary.library_id) return;
    mentionObjectsLoadedRef.current = activeLibrary.library_id;
    let cancelled = false;
    void api.memoryKnowledge("all", "")
      .then((res) => { if (!cancelled) setReferenceNotes(res.items || []); })
      .catch(() => { if (!cancelled) setReferenceNotes([]); });
    void api.questionBank({ state: "incorrect", limit: 30 })
      .then((res) => { if (!cancelled) setReferenceMistakes(res.items || []); })
      .catch(() => { if (!cancelled) setReferenceMistakes([]); });
    return () => { cancelled = true; };
  }, [mentionActive, activeLibrary]);

  type MentionCandidate = {
    type: MentionTab;
    id: string;
    title: string;
    subtitle: string;
    collection?: "material" | "wiki";
  };

  const mentionItems: MentionCandidate[] = effectiveMentionTab === "document"
    ? referenceDocuments.filter((document) => !mentionQuery || `${document.title} ${document.source}`.toLocaleLowerCase().includes(mentionQuery)).slice(0, 12).map((document) => ({
        type: "document",
        id: document.document_id,
        title: document.title || document.source,
        collection: document.collection,
        subtitle: document.collection === "wiki" ? "AI 整理 Wiki" : document.course || documentKindLabel(document.kind),
      }))
    : effectiveMentionTab === "note"
      ? referenceNotes.filter((note) => !mentionQuery || `${note.title} ${note.content}`.toLocaleLowerCase().includes(mentionQuery)).slice(0, 12).map((note) => ({
          type: "note",
          id: note.id,
          title: note.title || "未命名笔记",
          subtitle: note.scope === "global" ? "全局笔记" : "当前资料库笔记",
        }))
      : effectiveMentionTab === "mistake"
        ? referenceMistakes.filter((item) => !mentionQuery || `${item.question} ${(item.concepts || []).join(" ")}`.toLocaleLowerCase().includes(mentionQuery)).slice(0, 12).map((item) => {
            const cleanTitle = item.question.replace(/\s+/g, " ").trim();
            return {
              type: "mistake",
              id: String(item.id),
              title: cleanTitle.length > 48 ? `${cleanTitle.slice(0, 48)}…` : cleanTitle,
              subtitle: item.concepts?.length ? item.concepts.slice(0, 2).join(" · ") : (item.type_label || "错题"),
            };
          })
        : sessions.filter((session) => session.chat_session_id !== sessionId && (!mentionQuery || session.name.toLocaleLowerCase().includes(mentionQuery))).slice(0, 12).map((session) => ({
            type: "session",
            id: session.chat_session_id,
            title: session.name || "未命名会话",
            subtitle: new Date(session.last_active).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }),
          }));
  const hasAnyMentionSource = referenceDocuments.length > 0 || referenceNotes.length > 0 || referenceMistakes.length > 0 || sessions.some((session) => session.chat_session_id !== sessionId);
  const mentionOpen = mentionActive && !mentionDismissed && (mentionItems.length > 0 || Boolean(mention?.forcedTab) || (effectiveMentionTab !== "document" && hasAnyMentionSource));

  function chooseMention(item: MentionCandidate) {
    if (item.type === "session" && references.filter((reference) => reference.type === "session").length >= 3) {
      setError("每条消息最多引用 3 个历史会话。" );
      return;
    }
    if (item.type === "note" && references.filter((reference) => reference.type === "note").length >= 4) {
      setError("每条消息最多引用 4 条笔记。" );
      return;
    }
    if (item.type === "mistake" && references.filter((reference) => reference.type === "mistake").length >= 4) {
      setError("每条消息最多引用 4 道错题。" );
      return;
    }
    if (item.type === "document" && references.filter((reference) => reference.type === "document").length >= 8) {
      setError("每条消息最多引用 8 份资料。" );
      return;
    }
    setReferences((current) => current.some((reference) => reference.type === item.type && reference.id === item.id)
      ? current
      : [...current, { type: item.type, id: item.id, title: item.title, ...(item.type === "document" ? { collection: item.collection } : {}) }].slice(0, 12));
    setDraft((current) => current.replace(/@[^\s@]*$/, "").replace(/\s+$/, ""));
    setMentionDismissed(true);
    setMentionIndex(0);
    requestAnimationFrame(() => inputRef.current?.focus());
  }

  function switchMentionTab(tab: MentionTab) {
    setMentionTab(tab);
    setMentionIndex(0);
    if (rawMentionQuery === "资料" || rawMentionQuery === "笔记" || rawMentionQuery === "错题" || rawMentionQuery === "会话") {
      setDraft((current) => current.replace(/@(?:资料|笔记|错题|会话)$/, "@"));
    }
  }

  function chooseSlashItem(item: SlashItem) {
    setDraft(item.value);
    setPaletteDismissed(true);
    setPaletteIndex(0);
    requestAnimationFrame(() => inputRef.current?.focus());
  }

  useEffect(() => {
    if (!addMenuOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (addMenuRef.current && !addMenuRef.current.contains(event.target as Node)) {
        setAddMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    return () => window.removeEventListener("mousedown", onPointerDown);
  }, [addMenuOpen]);

  const openChatOcrConfirm = useCallback(async (target: {
    file: File;
    filename: string;
    replaceAttachmentIndex?: number;
  }) => {
    setPendingOcrTarget(target);
    setChatOcrError("");
    setChatOcrChecking(true);
    try {
      const capability = await api.ocrStatus();
      setChatOcrCapability(capability);
    } catch (reason) {
      setChatOcrCapability(null);
      setChatOcrError(userMessageFor(reason, "暂时无法检查 DeepSeek OCR 配置状态。"));
    } finally {
      setChatOcrChecking(false);
    }
  }, []);

  function startOcrForAttachedImage(index: number) {
    const item = attachments[index];
    if (!item || item.type !== "image" || !item.data_url) return;
    const match = /^data:([^;,]+);base64,(.+)$/.exec(item.data_url);
    if (!match) {
      setError("无法读取该图片内容以执行 OCR。");
      return;
    }
    try {
      const mime = match[1] || item.mime_type || "image/png";
      const binary = atob(match[2]);
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
      const file = new File([bytes], item.name || "image.png", { type: mime });
      void openChatOcrConfirm({
        file,
        filename: item.name || "图片",
        replaceAttachmentIndex: index,
      });
    } catch {
      setError("图片数据格式异常，无法发起 DeepSeek OCR。");
    }
  }

  async function confirmChatOcr() {
    if (!pendingOcrTarget || chatOcrRunning) return;
    setChatOcrRunning(true);
    setChatOcrError("");
    try {
      const result = await api.ocrChatAttachment(pendingOcrTarget.file, {
        confirmed: true,
        purpose: "rich_layout_recognition",
      });
      const extracted = result.attachment;
      const replaceIdx = pendingOcrTarget.replaceAttachmentIndex;
      setAttachments((current) => {
        if (typeof replaceIdx === "number" && replaceIdx >= 0 && replaceIdx < current.length) {
          const next = [...current];
          next[replaceIdx] = extracted;
          return next;
        }
        return [...current, extracted].slice(0, MAX_CHAT_ATTACHMENTS);
      });
      setPendingOcrTarget(null);
      const truncatedNote = extracted.warnings?.includes("ocr_page_truncated")
        ? "（部分页面内容较长已截断）"
        : "";
      notifyInfo(`已通过 DeepSeek OCR 提取「${extracted.name}」文字${truncatedNote}，可直接提问。`);
    } catch (reason) {
      setChatOcrError(userMessageFor(reason, "DeepSeek OCR 识别失败，请稍后重试。"));
    } finally {
      setChatOcrRunning(false);
    }
  }

  function openModelsSettings() {
    const next = new URLSearchParams(location.search);
    next.set("settings", "models");
    navigate({ pathname: location.pathname, search: `?${next.toString()}` });
  }

  const addFiles = useCallback(async (fileList: File[]) => {
    if (!fileList.length) return;
    const remaining = MAX_CHAT_ATTACHMENTS - useChatUiStore.getState().attachments.length;
    if (remaining <= 0) {
      setError(`每条消息最多添加 ${MAX_CHAT_ATTACHMENTS} 个附件。`);
      return;
    }
    const batch = fileList.slice(0, remaining);
    if (fileList.length > remaining) {
      setError(`每条消息最多添加 ${MAX_CHAT_ATTACHMENTS} 个附件，已截取前 ${remaining} 个。`);
    }
    setAttachmentBusy(true);
    try {
      const prepared: ChatAttachment[] = [];
      for (const file of batch) {
        try {
          prepared.push(await prepareChatAttachment(file));
        } catch (reason) {
          if (errorCodeOf(reason) === "attachment_extract_empty" && isOcrCapableFile(file.name)) {
            void openChatOcrConfirm({
              file,
              filename: file.name || "扫描文件",
            });
            continue;
          }
          setError(reason instanceof Error ? reason.message : `无法添加「${file.name || "附件"}」。`);
        }
      }
      if (prepared.length) {
        setAttachments((current) => [...current, ...prepared].slice(0, MAX_CHAT_ATTACHMENTS));
      }
    } finally {
      setAttachmentBusy(false);
    }
  }, [openChatOcrConfirm]);

  function handlePaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const items = Array.from(event.clipboardData?.items || []);
    const files: File[] = [];
    for (const item of items) {
      if (item.kind === "file") {
        const file = item.getAsFile();
        if (file) files.push(file);
      }
    }
    if (!files.length) return;
    event.preventDefault();
    void addFiles(files);
  }

  function handleDragOver(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer?.types?.includes("Files")) return;
    event.preventDefault();
    if (!composerDragging) setComposerDragging(true);
  }

  function handleDragLeave(event: DragEvent<HTMLDivElement>) {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setComposerDragging(false);
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer?.files?.length) return;
    event.preventDefault();
    setComposerDragging(false);
    void addFiles(Array.from(event.dataTransfer.files));
  }

  function removeAttachment(index: number) {
    setAttachments((current) => current.filter((_, idx) => idx !== index));
  }

  function artifactSurface(artifact: ChatArtifact) {
    switch (artifact.type) {
      case "knowledge_context":
        return <KnowledgeContextCard
          key={artifact.artifact_id}
          artifact={artifact}
          onShowContext={showKnowledgeContext}
          onOpenConcept={openConceptDetail}
          onOpenMap={(conceptId) => navigate("/knowledge-map", { state: { focusConceptId: conceptId } })}
        />;
      case "memory_confirmation":
        return <MemoryConfirmationCard key={artifact.artifact_id} artifact={artifact} busy={sending} onResolve={(item, action) => void resolveMemoryProposal(item, action)} />;
      case "settings_change":
        return <SettingsChangeCard key={artifact.artifact_id} artifact={artifact} busy={sending} onResolve={(item, action) => void resolveSettingsChange(item, action)} />;
      case "web_consent":
        return <WebConsentCard key={artifact.artifact_id} artifact={artifact} busy={sending} onResolve={(item, action) => void resolveWebConsent(item, action)} />;
      case "web_candidates":
        return <WebCandidatesCard
          key={artifact.artifact_id}
          artifact={artifact}
          selected={webSelections[artifact.search_id] || artifact.selected_candidate_ids || []}
          busy={sending}
          onToggle={toggleWebCandidate}
          onUse={(item) => void applyWebCandidates(item)}
        />;
      case "web_evidence":
        return <WebEvidenceCard key={artifact.artifact_id} artifact={artifact} />;
      case "ask_user":
        return <AskUserCard
          key={artifact.artifact_id}
          artifact={artifact}
          busy={sending}
          onAnswer={(item, answers) => void resolveInteraction(item, answers)}
          onSkip={(item) => void skipInteraction(item)}
        />;
      case "practice_ready":
        return <PracticeReadyCard key={artifact.artifact_id} artifact={artifact} starting={practiceStarting === artifact.artifact_id} onStart={(item) => void startPreparedPractice(item)} />;
      default:
        return null;
    }
  }

  const composer = (
    <form className="composer-wrap" onSubmit={(event) => void send(event)}>
      {paletteOpen && <div className="slash-palette" role="listbox" aria-label="命令与技能">
        <div className="slash-palette-heading"><Command size={14} /><span>命令与技能</span><small>Enter 选择 · Esc 关闭</small></div>
        <div className="slash-palette-list">{filteredSlashItems.map((item, index) => (
          <button type="button" role="option" aria-selected={index === paletteIndex} className={index === paletteIndex ? "active" : ""} key={item.value} onMouseDown={(event) => event.preventDefault()} onClick={() => chooseSlashItem(item)}>
            <span className="slash-item-icon">{item.kind === "skill" ? <Sparkles size={15} /> : <Command size={15} />}</span>
            <span><strong>{item.label}</strong><small>{item.description}</small></span>
            <i>{item.kind === "skill" ? "Skill" : "Command"}</i>
          </button>
        ))}</div>
      </div>}
      {mentionOpen && <div className="mention-palette" role="listbox" aria-label="引用资料、笔记、错题或会话">
        <div className="mention-tabs" role="tablist">
          <button type="button" role="tab" aria-selected={effectiveMentionTab === "document"} className={effectiveMentionTab === "document" ? "active" : ""} onMouseDown={(event) => event.preventDefault()} onClick={() => switchMentionTab("document")}><FileText size={14} />资料</button>
          <button type="button" role="tab" aria-selected={effectiveMentionTab === "note"} className={effectiveMentionTab === "note" ? "active" : ""} onMouseDown={(event) => event.preventDefault()} onClick={() => switchMentionTab("note")}><NotebookPen size={14} />笔记</button>
          <button type="button" role="tab" aria-selected={effectiveMentionTab === "mistake"} className={effectiveMentionTab === "mistake" ? "active" : ""} onMouseDown={(event) => event.preventDefault()} onClick={() => switchMentionTab("mistake")}><CircleAlert size={14} />错题</button>
          <button type="button" role="tab" aria-selected={effectiveMentionTab === "session"} className={effectiveMentionTab === "session" ? "active" : ""} onMouseDown={(event) => event.preventDefault()} onClick={() => switchMentionTab("session")}><MessageCircle size={14} />会话</button>
          <small>Tab 切换 · Enter 引用</small>
        </div>
        <div className="mention-list">
          {mentionItems.length > 0 ? mentionItems.map((item, index) => {
            const alreadySelected = references.some((reference) => reference.type === item.type && reference.id === item.id);
            return <button
              type="button"
              role="option"
              aria-selected={index === mentionIndex}
              key={`${item.type}:${item.id}`}
              className={[index === mentionIndex ? "active" : "", alreadySelected ? "selected" : ""].filter(Boolean).join(" ") || undefined}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => chooseMention(item)}
            >
              <span>
                {item.type === "document"
                  ? <FileText size={15} />
                  : item.type === "note"
                    ? <NotebookPen size={15} />
                    : item.type === "mistake"
                      ? <CircleAlert size={15} />
                      : <MessageCircle size={15} />}
              </span>
              <div><strong>{item.title}</strong><small>{item.subtitle}</small></div>
              {alreadySelected && <i className="mention-selected">已引用</i>}
            </button>;
          }) : (
            <p className="mention-empty">
              {effectiveMentionTab === "note"
                ? "当前暂无可引用的笔记"
                : effectiveMentionTab === "mistake"
                  ? "当前暂无可引用的错题"
                  : effectiveMentionTab === "session"
                    ? "暂无其他可引用的历史会话"
                    : "没有匹配的资料"}
            </p>
          )}
        </div>
      </div>}
      {pendingOcrTarget && (
        <section
          className="web-consent-card hitl-card pending"
          data-state={chatOcrCapability && !chatOcrCapability.available ? "rejected" : "pending"}
          role="region"
          aria-label="聊天附件 DeepSeek OCR 确认"
        >
          <header>
            <span><ScanText size={15} />DeepSeek OCR 识别附件</span>
            <strong className="hitl-status-pill">
              {chatOcrChecking
                ? "正在检查配置"
                : chatOcrCapability && !chatOcrCapability.available
                  ? "需先配置 DeepSeek"
                  : "需明确确认后上传"}
            </strong>
          </header>
          {chatOcrChecking ? (
            <p>正在检查 DeepSeek API Key 与 OCR 可用状态…</p>
          ) : chatOcrCapability?.available ? (
            <>
              <p>
                「{pendingOcrTarget.filename}」未提取到可选文字，可能是扫描版 PDF 或含图课件。确认后将上传至 DeepSeek 官方接口（{chatOcrCapability.endpoint_host}）进行版面与文字识别，结果仅用于本轮对话，不会改动本地文件或资料库。
              </p>
              <blockquote>{pendingOcrTarget.filename}</blockquote>
            </>
          ) : chatOcrCapability ? (
            <>
              <p>{chatOcrCapability.reason}</p>
              {chatOcrCapability.action && <p>{chatOcrCapability.action}</p>}
            </>
          ) : null}
          {chatOcrError && <p className="error-hint" role="alert">{chatOcrError}</p>}
          <footer>
            <button
              type="button"
              className="quiet-button"
              disabled={chatOcrRunning}
              onClick={() => setPendingOcrTarget(null)}
            >
              取消
            </button>
            {chatOcrCapability?.available ? (
              <button
                type="button"
                className="primary-button"
                disabled={chatOcrRunning || chatOcrChecking}
                onClick={() => void confirmChatOcr()}
              >
                <ScanText size={15} />{chatOcrRunning ? "正在识别文字…" : "确认并 OCR 识字"}
              </button>
            ) : chatOcrCapability && !chatOcrCapability.available ? (
              <button type="button" className="primary-button" onClick={openModelsSettings}>
                去设置 DeepSeek
              </button>
            ) : null}
          </footer>
        </section>
      )}
      {showVisionGuardrail && !pendingOcrTarget && (
        <div className="vision-guard-banner" role="status">
          <div className="vision-guard-copy">
            <strong>当前模型「{activeModelLabel}」不支持直接看图</strong>
            <small>拍题、几何图或手写草稿建议切换到多模态视觉模型；若为纯文字/公式图片也可经确认走 DeepSeek OCR 识字。</small>
          </div>
          <div className="vision-guard-actions">
            {visionModelOptions.length > 0 ? (
              <button
                type="button"
                className="primary-button"
                disabled={sending}
                onClick={() => void changeProvider(visionModelOptions[0].ref)}
              >
                切换到 {visionModelOptions[0].label}
              </button>
            ) : (
              <button type="button" className="primary-button" onClick={openModelsSettings}>
                配置视觉模型
              </button>
            )}
            <button
              type="button"
              className="quiet-button"
              disabled={sending}
              onClick={() => startOcrForAttachedImage(firstImageAttachmentIndex)}
            >
              <ScanText size={14} />OCR 识字后提问
            </button>
          </div>
        </div>
      )}
      <div
        className={`composer${composerDragging ? " dragging" : ""}`}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
      >
        <input
          ref={attachmentInputRef}
          type="file"
          multiple
          hidden
          accept="image/*,.pdf,.docx,.pptx,.md,.txt,.csv,.json,.yaml,.yml,.py,.js,.ts,.tsx,.jsx,.html,.css,.sql,.java,.c,.cpp,.go,.rs,.xml,.log"
          onChange={(event) => {
            const picked = Array.from(event.target.files || []);
            event.target.value = "";
            void addFiles(picked);
          }}
        />
        {(attachments.length > 0 || references.length > 0 || attachmentBusy) && (
          <div className="composer-attachments">
            {attachments.map((item, idx) => item.type === "image" && item.data_url ? (
              <span className="composer-att-image" key={`att-img:${idx}:${item.name}`} title={item.name}>
                <img src={item.data_url} alt={item.name} />
                <button type="button" aria-label={`移除图片 ${item.name}`} onClick={() => removeAttachment(idx)}><X size={11} /></button>
              </span>
            ) : (
              <span className="composer-att-file" key={`att-file:${idx}:${item.name}`} title={item.truncated ? `${item.name}（已截取前段正文）` : item.name}>
                <FileText size={13} />
                <span>{item.name}</span>
                {item.ocr_method === "deepseek_ocr" && <small>OCR</small>}
                {item.char_count ? <small>{item.char_count >= 1000 ? `${(item.char_count / 1000).toFixed(1)}k` : `${item.char_count}`}</small> : null}
                <button type="button" aria-label={`移除文件 ${item.name}`} onClick={() => removeAttachment(idx)}><X size={12} /></button>
              </span>
            ))}
            {references.map((reference) => (
              <span className="composer-att-file is-ref" key={`${reference.type}:${reference.id}`}>
                <button type="button" className="composer-att-open" onClick={() => openReference(reference)}>
                  {reference.type === "document"
                    ? <FileText size={12} />
                    : reference.type === "note"
                      ? <NotebookPen size={12} />
                      : reference.type === "mistake"
                        ? <CircleAlert size={12} />
                        : <MessageCircle size={12} />}
                  <span>{reference.title}</span>
                </button>
                <button type="button" aria-label={`移除引用 ${reference.title}`} onClick={() => removeReference(reference)}><X size={12} /></button>
              </span>
            ))}
            {attachmentBusy && <span className="composer-att-loading">正在读取附件…</span>}
          </div>
        )}
        {stashedDrafts.length > 0 && (
          <div className="composer-stash-bar" aria-label="暂存草稿">
            {stashedDrafts.map((item, idx) => (
              <span className="composer-stash-chip" key={`${idx}:${item.slice(0, 16)}`}>
                <button
                  type="button"
                  className="composer-stash-restore"
                  title="点击取回到输入框"
                  onClick={() => {
                    setDraft(item);
                    setStashedDrafts((current) => current.filter((_, i) => i !== idx));
                    inputRef.current?.focus();
                  }}
                >
                  {item.length > 28 ? `${item.slice(0, 28)}…` : item}
                </button>
                <button
                  type="button"
                  aria-label="删除暂存草稿"
                  onClick={() => setStashedDrafts((current) => current.filter((_, i) => i !== idx))}
                >
                  <X size={11} />
                </button>
              </span>
            ))}
          </div>
        )}
        <textarea
          ref={inputRef}
          rows={1}
          value={draft}
          disabled={!libraryReady}
          placeholder={sending ? "正在生成回答… 可继续起草下一条追问（Ctrl+Shift+S 暂存）" : "发消息，/ 调用指令，@ 引用资料 / 笔记 / 错题，或粘贴图片 / 文件…"}
          aria-label="消息"
          {...ime.compositionProps}
          onPaste={handlePaste}
          onChange={(event) => { setDraft(event.target.value); setPaletteDismissed(false); setMentionDismissed(false); setPaletteIndex(0); setMentionIndex(0); }}
          onKeyDown={(event) => {
          if (ime.isComposing(event) || isImeKeyEvent(event)) return;
            if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === "s") {
              event.preventDefault();
              stashOrPopDraft();
              return;
            }
            if (paletteOpen && event.key === "ArrowDown") {
              event.preventDefault();
              setPaletteIndex((current) => (current + 1) % filteredSlashItems.length);
              return;
            }
            if (paletteOpen && event.key === "ArrowUp") {
              event.preventDefault();
              setPaletteIndex((current) => (current - 1 + filteredSlashItems.length) % filteredSlashItems.length);
              return;
            }
            if (paletteOpen && (event.key === "Tab" || (event.key === "Enter" && !event.shiftKey))) {
              event.preventDefault();
              chooseSlashItem(filteredSlashItems[Math.min(paletteIndex, filteredSlashItems.length - 1)]);
              return;
            }
            if (paletteOpen && event.key === "Escape") {
              event.preventDefault();
              setPaletteDismissed(true);
              return;
            }
            if (mentionOpen && event.key === "ArrowDown" && mentionItems.length > 0) {
              event.preventDefault();
              setMentionIndex((current) => (current + 1) % mentionItems.length);
              return;
            }
            if (mentionOpen && event.key === "ArrowUp" && mentionItems.length > 0) {
              event.preventDefault();
              setMentionIndex((current) => (current - 1 + mentionItems.length) % mentionItems.length);
              return;
            }
            if (mentionOpen && event.key === "Tab") {
              event.preventDefault();
              const nextIdx = (MENTION_TABS.indexOf(effectiveMentionTab) + 1) % MENTION_TABS.length;
              switchMentionTab(MENTION_TABS[nextIdx]);
              return;
            }
            if (mentionOpen && event.key === "Enter" && !event.shiftKey && mentionItems.length > 0) {
              event.preventDefault();
              chooseMention(mentionItems[Math.min(mentionIndex, mentionItems.length - 1)]);
              return;
            }
            if (mentionOpen && event.key === "Escape") {
              event.preventDefault();
              setMentionDismissed(true);
              return;
            }
            if (event.key === "Escape" && sending && !previewCitation) {
              event.preventDefault();
              stopGeneration();
              return;
            }
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && !ime.isComposing(event)) {
              event.preventDefault();
              if (!sending) void send();
            }
          }}
        />
        <div className="composer-toolbar">
          <div className="composer-add-wrap" ref={addMenuRef}>
            <button
              type="button"
              className={`composer-add-btn${addMenuOpen ? " open" : ""}`}
              aria-label="添加图片、文件或资料"
              aria-expanded={addMenuOpen}
              title="添加图片、文件或引用资料（也支持直接粘贴 / 拖入）"
              disabled={sending}
              onClick={() => setAddMenuOpen((open) => !open)}
            >
              <Plus size={16} />
            </button>
            {addMenuOpen && (
              <div className="composer-add-menu" role="menu">
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => { setAddMenuOpen(false); attachmentInputRef.current?.click(); }}
                >
                  <ImagePlus size={15} />
                  <span><strong>上传图片或本地文件</strong><small>支持截图粘贴、PDF、Word、PPT、代码与文本</small></span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => { setAddMenuOpen(false); if (documents.length) openContext(); else navigate("/library"); }}
                >
                  <Library size={15} />
                  <span><strong>{documents.length ? "选择资料库参考范围" : "前往资料库导入资料"}</strong><small>也可输入 @ 快速引用资料或历史会话</small></span>
                </button>
              </div>
            )}
          </div>
          <ProjectSwitcher
            variant="composer"
            libraries={libraries}
            activeLibrary={activeLibrary}
            onSwitch={switchLibrary}
            onOpenSetup={openLibrarySetup}
            disabled={!libraryReady}
          />
          <button
            type="button"
            className={`composer-toggle-btn${webOnce ? " web-on" : ""}`}
            aria-pressed={webOnce}
            aria-label={webOnce ? "取消本轮联网搜索" : "本轮联网搜索"}
            title={webOnce ? "已开启本轮联网检索，点击取消" : "本轮允许检索公开网页候选"}
            disabled={sending}
            onClick={() => setWebOnce((value) => !value)}
          >
            <Globe2 size={15} />
            <span>联网</span>
          </button>
          {draft.trim() && (
            <IconButton label="暂存草稿（Ctrl+Shift+S）" title="暂存当前草稿（Ctrl+Shift+S）" type="button" onClick={stashOrPopDraft}>
              <BookmarkPlus size={15} />
            </IconButton>
          )}
          {selectedDocuments.length > 0 && <span className="composer-scope"><Library size={13} />{selectedDocuments.length} 份优先资料<button className="scope-mode-toggle" type="button" title={strictDocumentScope ? "当前只检索选中资料，点击恢复全库检索" : "当前检索全库并优先这些资料，点击限制为仅选中"} onClick={toggleStrictDocumentScope}>{strictDocumentScope ? "仅这些" : "全库优先"}</button><button type="button" aria-label="清空优先资料" title="清空优先资料" onClick={clearDocumentScope}><X size={12} /></button></span>}
          {webOnce && <span className="composer-web-scope"><Globe2 size={13} />本轮联网</span>}
          <div className="composer-right">
            <label className={`composer-select model ${activeProvider?.configured ? "connected" : "offline"}`} title="本会话使用的模型"><i /><ModelSelect providers={settings?.providers || []} label="当前模型" value={selectedProvider} onChange={(value) => void changeProvider(value)} /></label>
            <label className="composer-select depth" title="回答深度"><DropdownSelect ariaLabel="回答深度" value={settings?.preferences.assistant.answer_depth || "standard"} disabled={sending || !settings} onChange={(value) => void changeAnswerDepth(value as "concise" | "standard" | "deep")} options={[{ value: "concise", label: "简洁" }, { value: "standard", label: "标准" }, { value: "deep", label: "深入" }]} /></label>
            {sending ? (
              <button
                className={`send-button stop${stopping ? " is-stopping" : ""}`}
                type="button"
                disabled={stopping}
                aria-label={stopping ? "正在停止" : "停止生成"}
                title={stopping ? "正在停止…" : "停止生成（Esc）"}
                onClick={stopGeneration}
              >
                <Square size={14} />
              </button>
            ) : (
              <button
                className="send-button"
                type="submit"
                disabled={(!draft.trim() && attachments.length === 0) || !libraryReady || attachmentBusy}
                aria-label="发送"
                title="发送（Enter）"
                onClick={(event) => {
                  // Alma ux1StopGuard: ignore stray mouse click immediately after Stop -> Send morph (Enter still works).
                  if (event.detail > 0 && Date.now() < sendGuardUntilRef.current) {
                    event.preventDefault();
                  }
                }}
              >
                <ArrowUp size={17} />
              </button>
            )}
          </div>
        </div>
      </div>
    </form>
  );

  function saveAnswerToNotes(index: number) {
    const message = messages[index];
    if (!message || !message.content?.trim()) return;
    const prevUser = messages[index - 1]?.role === "user" ? messages[index - 1].content.trim() : "";
    const firstLine = message.content.trim().split("\n")[0]?.replace(/^#+\s*/, "").trim() || "";
    const title = (prevUser || firstLine || "对话笔记").replace(/\s+/g, " ").slice(0, 48);
    const content = message.content.trim().slice(0, 5000);
    const refs = (message.attribution?.sources || [])
      .filter((src) => src.source_type === "local" && src.document_id)
      .reduce<Array<{ document_id: string; chunk_id?: string; title: string; page?: number }>>((acc, src) => {
        if (!acc.some((item) => item.document_id === src.document_id)) {
          acc.push({
            document_id: src.document_id!,
            chunk_id: src.chunk_id || undefined,
            title: src.title,
            page: src.page || undefined,
          });
        }
        return acc;
      }, [])
      .slice(0, 8);
    void api.createMemoryKnowledge({
      scope: activeLibrary ? "library" : "global",
      kind: "course_insight",
      title,
      content,
      pinned: false,
      references: refs,
    }).then(() => {
      notifyInfo(`已记到我的笔记「${title}」`);
    }).catch((reason) => {
      notifyError(reason instanceof Error ? reason.message : "保存到笔记失败");
    });
  }

  const previewReaderPath = previewCitation ? readerLocation(previewCitation) : null;
  const previewDocumentSummary = previewCitation?.document_id
    ? (documents.find((doc) => doc.document_id === previewCitation.document_id) || {
        document_id: previewCitation.document_id,
        source: previewCitation.title || previewCitation.document_id,
        title: previewCitation.title || "引用资料",
        kind: "document",
        collection: previewCitation.collection === "wiki" ? "wiki" as const : "material" as const,
        content_role: "content" as const,
      })
    : undefined;
  const previewReturnLabel = useUiStore((state) => state.lastChatSessionTitle);

  return (
    <section className={"chat-page " + (!loading && !messages.length ? "is-empty" : "") + (previewCitation ? " has-preview" : "")}>
      <div className="chat-main-col">
        <div className="chat-scroll" ref={scrollRef}>
          {loading ? <LoadingState label="正在找回这段对话…" /> : messages.length ? (
            <ChatTranscript
              messages={messages}
              status={status}
              brandState={brandState}
              assistantName={settings?.preferences.assistant.display_name || "Bobodan"}
              sending={sending}
              streamSlow={streamSlow}
              onCheckStreamStatus={() => {
                if (!sessionIdRef.current) return;
                const reqAt = Date.now();
                void api.session(sessionIdRef.current)
                  .then((detail) => reconcileSnapshot(detail.messages, reqAt, sending))
                  .catch(() => undefined);
              }}
              onStopStream={stopGeneration}
              error={error || ""}
              truncated={truncated}
              onContinue={() => { clearTruncated(); void send(undefined, "请从中断处继续写，不要重复已经写过的内容。"); }}
              onPreparePractice={preparePractice}
              onSaveNote={saveAnswerToNotes}
              onFollowUp={(prompt) => void send(undefined, prompt)}
              onSelectionExplain={(quote) => {
                void send(undefined, "请用更直觉的方式详细解释你刚才回答里的这段内容：\n\n> " + quote.replace(/\n/g, "\n> "));
              }}
              onSelectionQuote={(quote) => {
                const snippet = "> " + quote.replace(/\n/g, "\n> ") + "\n\n";
                setDraft((current) => (current.trim() ? current.trimEnd() + "\n\n" + snippet : snippet));
                inputRef.current?.focus();
              }}
              onSelectionPractice={(quote) => {
                useHandoffStore.getState().setPracticeTopic(quote.slice(0, 400));
                navigate("/practice");
              }}
              onSelectionSaveNote={(quote) => {
                const title = quote.replace(/\s+/g, " ").trim().slice(0, 24) || "对话知识点摘录";
                void api.createMemoryKnowledge({
                  scope: "library",
                  kind: "course_insight",
                  title,
                  content: quote,
                  pinned: false,
                  references: [],
                }).then(() => {
                  notifyInfo("已记到我的笔记");
                }).catch((reason) => {
                  notifyError(reason instanceof Error ? reason.message : "保存笔记失败");
                });
              }}
              onRetry={retryMessage}
              renderArtifact={artifactSurface}
              onOpenReference={openReference}
              onOpenSources={showSourceContext}
              onOpenCitation={(source) => setPreviewCitation(source)}
            />
          ) : (
            <ChatWelcome
              libraryName={activeLibrary?.name || ""}
              error={error || ""}
              composer={composer}
              documentImporting={documentImporting}
              documents={documents}
              documentsUnavailable={documentsUnavailable}
              review={review}
              reviewStatus={reviewStatus}
              activePractices={activePractices}
              activePracticeStatus={activePracticeStatus}
              onApplyPrompt={applyPrompt}
              onImport={startDocumentImport}
              onOpenPractice={() => navigate("/practice")}
              onOpenExperience={() => navigate("/experience")}
              onPrimaryAction={(action: WelcomePrimaryAction) => {
                if (action.kind === "resume-practice") navigate(`/practice/${action.practiceSessionId}`);
                else if (action.kind === "review") navigate("/review");
                else if (action.kind === "library") navigate("/library");
                else if (action.kind === "experience") navigate("/experience");
                else if (action.kind === "import") startDocumentImport();
                else if (action.kind === "retry") void reloadLearningState();
              }}
            />
          )}
        </div>
        {messages.length > 0 && composer}
      </div>
      {previewCitation && previewCitation.document_id && previewDocumentSummary && (
        <aside className="chat-split-preview" style={{ width: `min(48%, calc(100% - 420px), ${previewWidth}px)` }} aria-label="引用原文分栏预览">
          <div
            className="chat-split-resizer"
            role="separator"
            aria-orientation="vertical"
            aria-label="拖拽调整引文预览宽度"
            onMouseDown={startPreviewResize}
          />
          <header className="chat-split-preview-header">
            <div>
              <span>引用原文对照</span>
              <h3>{previewCitation.title}</h3>
              {(previewCitation.heading || previewCitation.page || previewCitation.slide) && (
                <small>
                  {previewCitation.heading || (previewCitation.page ? `第 ${previewCitation.page} 页` : `第 ${previewCitation.slide} 页`)}
                </small>
              )}
            </div>
            <div className="chat-split-preview-actions">
              {previewReaderPath && (
                <button
                  type="button"
                  className="quiet-button"
                  onClick={() => navigate(previewReaderPath, {
                    state: location.pathname.startsWith("/chat/")
                      ? {
                          returnTo: location.pathname + location.search,
                          returnLabel: previewReturnLabel ? `返回对话 · ${previewReturnLabel}` : "返回刚才的对话",
                        }
                      : undefined,
                  })}
                >
                  <ExternalLink size={14} />全屏打开
                </button>
              )}
              <IconButton label="关闭原文预览" onClick={() => setPreviewCitation(null)}>
                <X size={16} />
              </IconButton>
            </div>
          </header>
          <div className="chat-split-preview-scroll" ref={previewScrollRef}>
            <Suspense fallback={<LoadingState label="正在加载引用原文…" />}>
              <LazyDocumentReader
                key={`${previewCitation.document_id}:${previewCitation.chunk_id || ""}`}
                documentId={previewCitation.document_id}
                collection={previewCitation.collection === "wiki" ? "wiki" : "material"}
                chunkId={previewCitation.chunk_id || null}
                documentSummary={previewDocumentSummary}
                scrollRef={previewScrollRef}
                onError={(msg) => notifyError(msg)}
              />
            </Suspense>
          </div>
        </aside>
      )}
    </section>
  );
}
