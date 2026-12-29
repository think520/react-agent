/**
 * DocumentReader — 阅读区的唯一渲染实现（④ 两套阅读实现合一，第 1 步）。
 *
 * 整块从 pages/ReaderPage.tsx 搬过来：小节加载、原文/按小节切换、PDF 内嵌、
 * 章节导轨（目录）、引用提示条、选区工具条都归它。api.* 的调用点与加载/错误
 * 语义跟搬之前逐字一致；顶栏、标签条、上一份/下一份仍留在路由外壳里。
 */

import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { BookOpen, Copy, Highlighter, List, MessageSquareText, NotebookPen, ScanText, X } from "lucide-react";
import ReactMarkdown from "react-markdown";
import { createPortal } from "react-dom";
import { useLocation, useNavigate } from "react-router-dom";

import type { SelectionAnchor } from "../hooks/useTextSelection";
import { EmptyState, LoadingState } from "./common";
import { MathText } from "./MathText";
import { SelectionActionBar } from "./SelectionActionBar";
import { api, documentAssetUrl, documentRawEmbedUrl, downloadDocumentRaw, fetchDocumentRawText, splitFrontmatter } from "../lib/api";
import { userMessageFor } from "../lib/errorHints";
import { SafeMarkdownLink } from "../lib/markdownLinks";
import { MARKDOWN_REHYPE_PLUGINS, MARKDOWN_REMARK_PLUGINS, normalizeMathDelimiters } from "../lib/markdownMath";
import { HIGHLIGHT_CLASS, highlightQuote, unwrapHighlight } from "../lib/domHighlight";
import { anchorDraftFromRange } from "../lib/readerAnchors";
import { READER_VIEW_KEY, resolveReaderView, type ReaderView } from "../lib/readerView";
import { readerEmptyState } from "../lib/readerEmptyState";
import { shouldIgnoreShortcut } from "../lib/ime";
import { ReaderAnchorsPanel, anchorLocateChunkId, type ReaderAnchor } from "./ReaderAnchorsPanel";
import {
  appendHighlightToNoteContent,
  buildHighlightQuoteBlock,
  formatHighlightsSummaryNote,
  formatSingleHighlightNote,
  mergeDocumentReferences,
} from "../lib/readerNoteDraft";
import { useHandoffStore } from "../stores/handoffStore";
import { notifyInfo } from "../stores/noticeStore";
import { useReaderTabsStore } from "../stores/readerTabsStore";
import { useUiStore } from "../stores/uiStore";
import type { DocumentSection, DocumentSummary, OcrCapabilityStatus, PersonalKnowledgeItem } from "../types";

export interface DocumentReaderProps {
  /** 要读的资料 id（外壳从路由参数解析出来的那个）。 */
  documentId: string;
  /** 资料库集合：决定相关笔记与请求的 collection。 */
  collection: "material" | "wiki";
  /** 引用/搜索跳转带进来的 chunk_id（可选）：到了就切分段并定位那一段。 */
  chunkId?: string | null;
  /** 外壳的资料列表里已经查到的那一份（元数据 + 原件信息），不重复请求。 */
  documentSummary: DocumentSummary;
  /** 外壳的滚动容器：阅读进度按它的 scrollTop 记账（外壳自己还用它恢复标签位置）。 */
  scrollRef?: RefObject<HTMLElement | null>;
  /** 阅读区里的数据错误仍旧由外壳的 ErrorNotice 显示；请传稳定引用（setState 本身稳定）。 */
  onError?: (message: string) => void;
  /** 小节加载好后回给外壳一份：顶栏的「提取概念」用它判断按钮可用与正文内容。 */
  onSectionsLoaded?: (sections: DocumentSection[]) => void;
  /** OCR 或内容刷新后通知外壳更新文件树与文档元数据（避免左侧灰点不刷新）。 */
  onDocumentUpdated?: (document: DocumentSummary) => void;
  /** 外壳保存资料编辑后递增，用来重新拉一次小节。 */
  reloadToken?: number;
}

export function computeReaderRailTop(scroller: HTMLElement | null): number {
  if (!scroller) return 88;
  const scrollerTop = scroller.getBoundingClientRect().top;
  let floorTop = scrollerTop;
  for (const bar of scroller.querySelectorAll<HTMLElement>(".reader-topbar, .reader-tabs")) {
    const rect = bar.getBoundingClientRect();
    if (rect.height > 0 && rect.bottom > floorTop && rect.top <= scrollerTop + 140) {
      floorTop = Math.max(floorTop, rect.bottom);
    }
  }
  if (floorTop > 0) {
    return Math.max(64, Math.round(floorTop) + 12);
  }
  return 88;
}

export function DocumentReader({
  documentId,
  collection,
  chunkId = null,
  documentSummary,
  scrollRef,
  onError,
  onSectionsLoaded,
  onDocumentUpdated,
  reloadToken = 0,
}: DocumentReaderProps) {
  const location = useLocation();
  const navigate = useNavigate();
  const selectedDocumentIds = useUiStore((state) => state.documentScope);
  const toggleDocumentScope = useUiStore((state) => state.toggleDocumentScope);

  const [sections, setSections] = useState<DocumentSection[]>([]);
  const [detailError, setDetailError] = useState("");
  const [relatedNotes, setRelatedNotes] = useState<PersonalKnowledgeItem[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);
  const [ocrDocOverride, setOcrDocOverride] = useState<DocumentSummary | null>(null);
  const [ocrPanelOpen, setOcrPanelOpen] = useState(false);
  const [ocrCapability, setOcrCapability] = useState<OcrCapabilityStatus | null>(null);
  const [ocrChecking, setOcrChecking] = useState(false);
  const [ocrRunning, setOcrRunning] = useState(false);
  const [ocrError, setOcrError] = useState("");
  const [ocrNotice, setOcrNotice] = useState("");
  const [highlightedChunk, setHighlightedChunk] = useState<string | null>(null);
  const [selectionQuote, setSelectionQuote] = useState("");
  // W1 E7：这份资料上的划线（每条带 resolution：还能不能指到）。
  const [readerAnchors, setReaderAnchors] = useState<ReaderAnchor[]>([]);
  const [anchorError, setAnchorError] = useState("");
  const [savingNote, setSavingNote] = useState(false);
  const [pendingNoteAction, setPendingNoteAction] = useState<
    | { kind: "single"; quote: string; chunkId?: string | null; heading?: string | null }
    | { kind: "all" }
    | null
  >(null);
  const [noteFeedback, setNoteFeedback] = useState("");
  const [view, setView] = useState<ReaderView>(() => {
    try {
      return window.localStorage.getItem(READER_VIEW_KEY) === "sections" ? "sections" : "original";
    } catch {
      return "original";
    }
  });
  const [forcedSections, setForcedSections] = useState(false);
  const [pendingChunk, setPendingChunk] = useState<string | null>(null);
  const [originalText, setOriginalText] = useState("");
  const [originalLoaded, setOriginalLoaded] = useState(false);
  const [originalError, setOriginalError] = useState("");
  const [railOpen, setRailOpen] = useState(false);
  const [tickHoverOpen, setTickHoverOpen] = useState(false);
  const [railTop, setRailTop] = useState(88);
  const [generatingAnchorQuiz, setGeneratingAnchorQuiz] = useState(false);
  const [activeChunkId, setActiveChunkId] = useState<string | null>(null);
  const railListRef = useRef<HTMLDivElement | null>(null);
  const readingOpenedRef = useRef(false);
  const lastProgressRef = useRef(0);
  // Closing the rail mounts the 64px edge zone under the pointer, and the browser
  // 2026-09-24（用户反馈）：原来右边缘有一条 64px 悬停带，鼠标一进去就弹出目录 ——
  // 而滚动条只有 8px、正好压在带子底下，于是"想拖滚动条翻页"永远变成"弹出目录"。
  // 悬停触发**整个删掉**：只留工具条按钮与 [ / ] 热键，右边缘彻底还给滚动条。
  const closeRail = useCallback(() => setRailOpen(false), []);

  /** 打开目录时算一次"我在哪一节"（不做常驻监听）。 */
  const currentSectionChunkId = useCallback((): string | null => {
    const scroller = scrollRef?.current;
    if (!scroller || !sections.length) return null;
    const top = scroller.getBoundingClientRect().top + 8;
    const anchors = Array.from(scroller.querySelectorAll<HTMLElement>("[data-chunk-id]"));
    if (anchors.length) {
      let current = anchors[0].dataset.chunkId || null;
      for (const anchor of anchors) {
        if (anchor.getBoundingClientRect().top <= top) current = anchor.dataset.chunkId || current;
        else break;
      }
      return current;
    }
    // 「原文」视图没有分段锚点：按标题文本找 h1–h6。找不到就不高亮 —— 不猜。
    const normalize = (value: string) => value.replace(/\s+/g, " ").trim();
    const byHeading = new Map<string, string>();
    for (const section of sections) {
      const key = normalize(section.heading || "");
      if (key && !byHeading.has(key)) byHeading.set(key, section.chunk_id);
    }
    let current: string | null = null;
    for (const heading of Array.from(scroller.querySelectorAll<HTMLElement>("h1, h2, h3, h4, h5, h6"))) {
      if (heading.getBoundingClientRect().top > top) break;
      const chunkId = byHeading.get(normalize(heading.textContent || ""));
      if (chunkId) current = chunkId;
    }
    return current;
  }, [scrollRef, sections]);

  const openRailPanel = useCallback(() => {
    setActiveChunkId(currentSectionChunkId());
    setRailOpen(true);
  }, [currentSectionChunkId]);

  useEffect(() => {
    if (!railOpen || !activeChunkId) return;
    const button = railListRef.current?.querySelector<HTMLElement>(`[data-rail-chunk="${activeChunkId}"]`);
    button?.scrollIntoView?.({ block: "nearest" });
  }, [railOpen, activeChunkId]);

  useEffect(() => {
    const scroller = scrollRef?.current ?? null;
    const measure = () => {
      if (!scroller) return;
      // Keep the fixed TOC panel & tick rail cleanly below any page toolbar/sticky tab strip above the reader body.
      setRailTop(computeReaderRailTop(scroller));
    };
    measure();
    window.addEventListener("resize", measure);
    const observer = typeof ResizeObserver !== "undefined" && scroller?.parentElement
      ? new ResizeObserver(measure)
      : null;
    if (observer && scroller?.parentElement) observer.observe(scroller.parentElement);
    return () => {
      window.removeEventListener("resize", measure);
      observer?.disconnect();
    };
  }, [scrollRef, railOpen, tickHoverOpen, documentId]);

  // selectedId / selected 沿用外壳里的名字，搬过来的调用点一行都不用改。
  const selectedId = documentId;
  const selected = ocrDocOverride && ocrDocOverride.document_id === documentSummary.document_id
    ? ocrDocOverride
    : documentSummary;
  const ocrSupported = Boolean(
    collection === "material"
    && selected?.has_original
    && (selected?.ocr_supported ?? /\.(pdf|pptx?|docx?)$/i.test(selected?.source || "")),
  );
  const ocrRecommended = ocrSupported
    && ["empty", "partial", "error"].includes(selected?.extraction_status || "");
  // 视图规则是纯函数（src/lib/readerView.ts）：默认原文、pdf 走内嵌阅读器、
  // 浏览器排不了的格式不给切换、跳转时强制分段且不动偏好。
  const readerView = resolveReaderView({
    hasOriginal: Boolean(selected?.has_original),
    source: selected?.source,
    preference: view,
    forcedSections,
  });
  const canShowOriginal = readerView.showSwitch;
  const inlineOriginal = readerView.inlineKind;
  const effectiveView = readerView.view;
  const showOriginal = readerView.view === "original";
  const originalParts = splitFrontmatter(originalText);
  const emptyState = readerEmptyState(selected);
  const arrivedViaCitation = Boolean(chunkId) && forcedSections;
  // PDF 的原件没法高亮（浏览器内置阅读器不暴露文本），所以定位只能发生在"按小节"
  // 视图里——这句话要说清楚，否则用户会以为原件那边也该亮起来。
  const citationBarText =
    inlineOriginal === "pdf"
      ? "已定位到引用段落 · PDF 原件无法高亮，已在「按小节」"
      : "已定位到引用段落";

  const scrollToChunk = useCallback((targetChunkId: string) => {
    const target = Array.from(document.querySelectorAll<HTMLElement>("[data-chunk-id]"))
      .find((element) => element.dataset.chunkId === targetChunkId);
    if (!target) return;
    setHighlightedChunk(targetChunkId);
    target.scrollIntoView({ block: "center", behavior: "smooth" });
  }, []);
  const setTabScroll = useReaderTabsStore((state) => state.setScroll);

  useEffect(() => {
    setSelectionQuote("");
    setRelatedNotes([]);
    setPendingNoteAction(null);
    setNoteFeedback("");
    setOcrDocOverride(null);
    setOcrPanelOpen(false);
    setOcrError("");
    setOcrNotice("");
    if (!chunkId) setHighlightedChunk(null);
    if (!selectedId) { setSections([]); onSectionsLoaded?.([]); return; }
    let cancelled = false;
    setDetailLoading(true);
    setDetailError("");
    void api.document(selectedId)
      .then((result) => {
        if (cancelled) return;
        setSections(result.sections);
        // 顶栏的「提取概念」要用同一份小节，这里把结果回给外壳一份。
        onSectionsLoaded?.(result.sections);
      })
      .catch((reason: Error) => {
        if (!cancelled) {
          setDetailError(reason.message);
          onError?.(reason.message);
        }
      })
      .finally(() => { if (!cancelled) setDetailLoading(false); });
    if (collection === "material") {
      void api.documentAnchors(selectedId)
        .then((result) => { if (!cancelled) setReaderAnchors(result.anchors || []); })
        .catch(() => { if (!cancelled) setReaderAnchors([]); });
    }
    if (collection === "material") {
      void api.knowledgeByDocument(selectedId)
        .then((result) => { if (!cancelled) setRelatedNotes(result.items); })
        .catch(() => { if (!cancelled) setRelatedNotes([]); });
    }
    return () => { cancelled = true; };
    // chunkId 决定这次进入是否带引用片段（要不要保留高亮），列进依赖；
    // reloadToken 是外壳在资料被编辑保存后递增的重取信号。
  }, [selectedId, collection, chunkId, reloadToken, onError, onSectionsLoaded]);

  useEffect(() => {
    readingOpenedRef.current = false;
    lastProgressRef.current = 0;
    if (!selectedId || detailLoading || !sections.length) return;
    let visibleSeconds = 0;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      visibleSeconds += 1;
      if (visibleSeconds < 10 || readingOpenedRef.current) return;
      readingOpenedRef.current = true;
      void api.updateReadingProgress(selectedId, lastProgressRef.current, true).catch(() => undefined);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [selectedId, detailLoading, sections.length]);

  // 跳转（搜索/引用）一律走分段视图：高亮靠"一 chunk 一个 DOM 节点"，而 chunk 的
  // char 偏移是相对 section 文本算的（2026-09-23 验证），映射回整篇文件并不便宜。
  useEffect(() => {
    if (highlightedChunk) setForcedSections(true);
  }, [highlightedChunk]);

  // 复审发现的 bug：forcedSections 是"本次跳转"的临时状态，换资料必须复位，
  // 否则跳转过一次之后，后面每份资料都会停在分段视图（而偏好并没有变）。
  useEffect(() => {
    if (chunkId) return;
    setForcedSections(false);
    setPendingChunk(null);
  }, [selectedId, chunkId]);

  // 从原文/PDF 视图发起的跳转：等分段视图渲染出 [data-chunk-id] 之后再滚动高亮。
  // 引用跳转的落点交给下面那个 section 的 ref 回调：节点挂载那一刻就知道"到了"。
  // 这里曾经用 useEffect + querySelectorAll 去"找"目标，实测证明它在目标绘制之前
  // 就把 pending 清掉了（pending=- 而 hl=-、DOM 里却已有 64 个节点）。

  // 从别处（聊天的「查看来源」）带着 chunk 进来：落到分段视图并定位那一段。
  // 之前阅读器完全不读这个参数，于是"跳过来找不到引用的段落"。
  useEffect(() => {
    if (!chunkId) return;
    setForcedSections(true);
    setPendingChunk(chunkId);
  }, [chunkId]);

  useEffect(() => {
    setOriginalText("");
    setOriginalError("");
    setOriginalLoaded(false);
    if (!selected || !canShowOriginal || !showOriginal) return;
    let cancelled = false;
    void fetchDocumentRawText(selected.document_id)
      .then((text) => {
        if (!cancelled) {
          setOriginalText(text);
          setOriginalLoaded(true);
        }
      })
      .catch((reason) => {
        if (!cancelled) setOriginalError(reason instanceof Error ? reason.message : "无法读取原文。");
      });
    return () => {
      cancelled = true;
    };
  }, [selected, canShowOriginal, showOriginal]);

  function chooseView(next: ReaderView) {
    setForcedSections(false);
    setView(next);
    try {
      window.localStorage.setItem(READER_VIEW_KEY, next);
    } catch {
      // 隐私模式：不记住也无妨，默认就是原文
    }
  }

  // 滚动容器由外壳持有（顶栏与标签条也在里面），所以滚动记账在这里挂被动监听并做 160ms 防抖，
  // 杜绝每像素写 Zustand persist / localStorage 导致的阅读器 4 级滚动雪崩。
  const scrollSaveTimerRef = useRef<number | null>(null);
  const recordReadingProgress = useCallback(() => {
    const element = scrollRef?.current;
    if (!element || !selectedId) return;
    const top = element.scrollTop;
    if (scrollSaveTimerRef.current !== null) window.clearTimeout(scrollSaveTimerRef.current);
    scrollSaveTimerRef.current = window.setTimeout(() => {
      scrollSaveTimerRef.current = null;
      setTabScroll(selectedId, top);
    }, 160);
    if (!readingOpenedRef.current) return;
    const available = element.scrollHeight - element.clientHeight;
    const raw = available > 0 ? Math.round((top / available) * 100) : 100;
    const progress = raw >= 100 ? 100 : Math.floor(raw / 10) * 10;
    if (progress < 10 || progress <= lastProgressRef.current) return;
    lastProgressRef.current = progress;
    void api.updateReadingProgress(selectedId, progress).catch(() => undefined);
  }, [scrollRef, selectedId, setTabScroll]);

  useEffect(() => {
    const element = scrollRef?.current;
    if (!element) return;
    element.addEventListener("scroll", recordReadingProgress, { passive: true });
    return () => {
      element.removeEventListener("scroll", recordReadingProgress);
      if (scrollSaveTimerRef.current !== null) {
        window.clearTimeout(scrollSaveTimerRef.current);
        scrollSaveTimerRef.current = null;
      }
    };
  }, [scrollRef, recordReadingProgress]);

  // 章节目录的开关键（] 开、[ 关、Esc 关）：顶栏那半边（Shift+J/K）留在了外壳里。
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key !== "Escape" && shouldIgnoreShortcut(e)) return;
      if (e.key === "[") closeRail();
      if (e.key === "]") openRailPanel();
      if (e.key === "Escape" && railOpen) {
        e.preventDefault();
        setRailOpen(false);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [closeRail, openRailPanel, railOpen]);

  // 选区工具条要**贴着选区**出现（用户反馈：原来钉在正文顶部，选到文章中间时离得很远）。
  // 记下 Range 本身，滚动时按它重算位置 —— Range 会跟着文档走，不需要缓存坐标。
  const selectionRangeRef = useRef<Range | null>(null);
  const [selectionAnchor, setSelectionAnchor] = useState<SelectionAnchor | null>(null);

  function computeAnchor(range: Range): SelectionAnchor {
    const startEl = range.startContainer instanceof Element
      ? range.startContainer
      : range.startContainer.parentElement;
    const rect = typeof range.getBoundingClientRect === "function"
      ? range.getBoundingClientRect()
      : startEl?.getBoundingClientRect() || { left: 200, top: 120, bottom: 140, width: 80 };
    const placement = rect.top < 76 ? "below" : "above";
    return {
      x: rect.left + rect.width / 2,
      y: placement === "above" ? rect.top - 10 : rect.bottom + 10,
      placement,
    };
  }

  function clearReaderSelection() {
    setSelectionQuote("");
    selectionRangeRef.current = null;
    setSelectionAnchor(null);
    window.getSelection()?.removeAllRanges();
  }

  function extractVisibleSelectionText(selection: Selection | null): string {
    if (!selection || selection.rangeCount === 0 || selection.isCollapsed) return "";
    const range = selection.getRangeAt(0);
    const fragment = range.cloneContents();
    if (fragment.querySelectorAll) {
      fragment.querySelectorAll(".katex-mathml").forEach((node) => node.remove());
    }
    return (fragment.textContent || selection.toString() || "").replace(/\n{3,}/g, "\n\n").trim();
  }

  function captureSelection() {
    const selection = window.getSelection();
    const text = extractVisibleSelectionText(selection);
    setSelectionQuote(text.slice(0, 1200));
    if (!selection || selection.rangeCount === 0 || selection.isCollapsed || !text) {
      selectionRangeRef.current = null;
      setSelectionAnchor(null);
      return;
    }
    const range = selection.getRangeAt(0).cloneRange();
    selectionRangeRef.current = range;
    setSelectionAnchor(computeAnchor(range));
  }

  useEffect(() => {
    const reposition = () => {
      const range = selectionRangeRef.current;
      if (!range) return;
      setSelectionAnchor(computeAnchor(range));
    };
    const onEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && selectionRangeRef.current) {
        event.preventDefault();
        setSelectionQuote("");
        selectionRangeRef.current = null;
        setSelectionAnchor(null);
        window.getSelection()?.removeAllRanges();
      }
    };
    window.addEventListener("scroll", reposition, true);
    window.addEventListener("resize", reposition);
    window.addEventListener("keydown", onEscape);
    return () => {
      window.removeEventListener("scroll", reposition, true);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("keydown", onEscape);
    };
  }, []);

  async function copySelection() {
    if (!selectionQuote) return;
    try {
      await navigator.clipboard?.writeText(selectionQuote);
      notifyInfo("已复制选中内容");
      clearReaderSelection();
    } catch {
      clearReaderSelection();
    }
  }

  function askAboutSelection() {
    if (!selectionQuote || !selected) return;
    useHandoffStore.getState().setChatDraft(
      "请结合资料《" + (selected.title || selected.source) + "》解释下面这段内容：\n\n> " + selectionQuote.replace(/\n/g, "\n> "),
    );
    if (!selectedDocumentIds.includes(selected.document_id) && selected.collection === "material") {
      toggleDocumentScope(selected.document_id);
    }
    navigate("/chat");
  }

  // W1 E7 + Wave A5：把划线画进正文（按小节视图与原文视图均支持）。React 重渲染会重建这段 DOM，
  // 所以每次渲染后都对齐一次：不再需要的撤掉、缺的补上 —— 幂等且不写 state，不会引发循环。
  useEffect(() => {
    const sectionElements = Array.from(document.querySelectorAll<HTMLElement>("[data-chunk-id]"));
    if (sectionElements.length) {
      const wanted = new Map<string, Set<string>>();
      readerAnchors.forEach((anchor) => {
        if (!anchor.chunk_id || !anchor.quote) return;
        const quotes = wanted.get(anchor.chunk_id) || new Set<string>();
        quotes.add(anchor.quote);
        wanted.set(anchor.chunk_id, quotes);
      });
      sectionElements.forEach((element) => {
        const quotes = wanted.get(element.dataset.chunkId || "") || new Set<string>();
        const marks = Array.from(element.querySelectorAll<HTMLElement>(`mark.${HIGHLIGHT_CLASS}`));
        marks.forEach((mark) => {
          if (!quotes.has(mark.dataset.quote || "")) unwrapHighlight(mark);
        });
        quotes.forEach((quote) => {
          // 同段多条划线是常态：只跳过"这一条已经画过"的，其余照画。
          if (marks.some((mark) => mark.isConnected && mark.dataset.quote === quote)) return;
          highlightQuote(element, quote);
        });
      });
    }
    const originalElement = document.querySelector<HTMLElement>(".reader-original");
    if (originalElement) {
      const allQuotes = new Set<string>();
      readerAnchors.forEach((anchor) => {
        if (anchor.quote) allQuotes.add(anchor.quote);
      });
      const marks = Array.from(originalElement.querySelectorAll<HTMLElement>(`mark.${HIGHLIGHT_CLASS}`));
      marks.forEach((mark) => {
        if (!allQuotes.has(mark.dataset.quote || "")) unwrapHighlight(mark);
      });
      allQuotes.forEach((quote) => {
        if (marks.some((mark) => mark.isConnected && mark.dataset.quote === quote)) return;
        highlightQuote(originalElement, quote);
      });
    }
  }, [readerAnchors, sections, showOriginal, originalText, detailLoading]);

  // W1 E7 + Wave A5：把选区存成划线锚点（原文与按小节视图均可反查小节）。
  async function saveAnchorFromSelection() {
    if (!selected) return;
    const range = selectionRangeRef.current;
    const draft = anchorDraftFromRange(
      range,
      sections.map((section) => ({ chunk_id: section.chunk_id, text: section.text, heading: section.heading })),
    );
    clearReaderSelection();
    if (!draft) {
      setAnchorError("当前文档尚未提取出可定位的小节，暂时无法划线。");
      return;
    }
    setAnchorError("");
    try {
      await api.createDocumentAnchor(selected.document_id, {
        chunk_id: draft.chunk_id,
        quote: draft.quote,
        char_start: draft.char_start,
        char_end: draft.char_end,
      });
      const result = await api.documentAnchors(selected.document_id);
      setReaderAnchors(result.anchors || []);
    } catch (reason) {
      setAnchorError(reason instanceof Error ? reason.message : "划线没能保存。");
    }
  }

  async function removeAnchor(anchor: ReaderAnchor) {
    try {
      await api.deleteDocumentAnchor(anchor.anchor_id);
      setReaderAnchors((current) => current.filter((item) => item.anchor_id !== anchor.anchor_id));
    } catch (reason) {
      setAnchorError(reason instanceof Error ? reason.message : "划线没能删除。");
    }
  }

  function sectionHeadingForChunk(cid?: string | null): string | null {
    if (!cid) return null;
    return sections.find((section) => section.chunk_id === cid)?.heading ?? null;
  }

  async function commitNewNote(
    action: { kind: "single"; quote: string; chunkId?: string | null; heading?: string | null } | { kind: "all" },
  ) {
    if (!selected) return;
    const docTitle = selected.title || selected.source;
    setSavingNote(true);
    setAnchorError("");
    try {
      const draft = action.kind === "single"
        ? formatSingleHighlightNote(action.quote, docTitle, action.heading)
        : formatHighlightsSummaryNote(
          readerAnchors.map((anchor) => {
            const cid = anchorLocateChunkId(anchor);
            return { quote: anchor.quote, heading: sectionHeadingForChunk(cid) };
          }),
          docTitle,
        );
      const rawRefs = action.kind === "single"
        ? [{ document_id: selected.document_id, title: docTitle, chunk_id: action.chunkId ?? undefined }]
        : readerAnchors.map((anchor) => ({
          document_id: selected.document_id,
          title: docTitle,
          chunk_id: anchorLocateChunkId(anchor) || undefined,
        }));
      const created = await api.createMemoryKnowledge({
        scope: "library",
        kind: "course_insight",
        title: draft.title,
        content: draft.content,
        pinned: false,
        references: mergeDocumentReferences([], rawRefs),
      });
      setRelatedNotes((current) => [created.item, ...current]);
      setPendingNoteAction(null);
      setNoteFeedback(`已保存到新笔记「${created.item.title}」`);
    } catch (reason) {
      setAnchorError(reason instanceof Error ? reason.message : "笔记未能保存。");
    } finally {
      setSavingNote(false);
    }
  }

  async function commitAppendToNote(
    note: PersonalKnowledgeItem,
    action: { kind: "single"; quote: string; chunkId?: string | null; heading?: string | null } | { kind: "all" },
  ) {
    if (!selected) return;
    const docTitle = selected.title || selected.source;
    setSavingNote(true);
    setAnchorError("");
    try {
      const addition = action.kind === "single"
        ? buildHighlightQuoteBlock(action.quote, docTitle, action.heading)
        : readerAnchors
          .map((anchor) => buildHighlightQuoteBlock(
            anchor.quote,
            docTitle,
            sectionHeadingForChunk(anchorLocateChunkId(anchor)),
          ))
          .join("\n\n");
      const rawRefs = action.kind === "single"
        ? [{ document_id: selected.document_id, title: docTitle, chunk_id: action.chunkId ?? undefined }]
        : readerAnchors.map((anchor) => ({
          document_id: selected.document_id,
          title: docTitle,
          chunk_id: anchorLocateChunkId(anchor) || undefined,
        }));
      const appended = appendHighlightToNoteContent(note.content, addition);
      const refs = mergeDocumentReferences(note.references, rawRefs);
      const updated = await api.updateMemoryKnowledge(note.id, note.revision, {
        title: note.title,
        content: appended.content,
        pinned: note.pinned,
        references: refs,
      });
      setRelatedNotes((current) => current.map((item) => (item.id === note.id ? updated.item : item)));
      setPendingNoteAction(null);
      setNoteFeedback(
        appended.truncated
          ? `已追加到「${note.title}」，笔记接近长度上限（部分内容未写入），建议另建新笔记。`
          : `已追加到笔记「${note.title}」`,
      );
    } catch (reason) {
      setAnchorError(reason instanceof Error ? reason.message : "未能追加到笔记。");
    } finally {
      setSavingNote(false);
    }
  }

  async function triggerNoteAction(
    action: { kind: "single"; quote: string; chunkId?: string | null; heading?: string | null } | { kind: "all" },
  ) {
    if (action.kind === "all" && !readerAnchors.length) return;
    setAnchorError("");
    setNoteFeedback("");
    if (relatedNotes.length > 0) {
      setPendingNoteAction(action);
      return;
    }
    await commitNewNote(action);
  }

  function saveAnchorToNote(anchor: ReaderAnchor) {
    const cid = anchorLocateChunkId(anchor);
    void triggerNoteAction({
      kind: "single",
      quote: anchor.quote,
      chunkId: cid,
      heading: sectionHeadingForChunk(cid),
    });
  }

  function saveAllAnchorsToNote() {
    void triggerNoteAction({ kind: "all" });
  }

  async function saveNoteFromSelection() {
    if (!selectionQuote || !selected) return;
    const range = selectionRangeRef.current;
    const draft = anchorDraftFromRange(
      range,
      sections.map((section) => ({ chunk_id: section.chunk_id, text: section.text, heading: section.heading })),
    );
    const cid = draft?.chunk_id ?? null;
    const quote = selectionQuote;
    clearReaderSelection();
    await triggerNoteAction({
      kind: "single",
      quote,
      chunkId: cid,
      heading: sectionHeadingForChunk(cid),
    });
  }

  // TASKS_LIBRARY_REWORK task 2: selection -> practice.
  function createPracticeFromSelection() {
    if (!selectionQuote || !selected) return;
    useHandoffStore.getState().setPracticeTopic(
      "《" + (selected.title || selected.source) + "》\n\n> " + selectionQuote.slice(0, 400),
    );
    navigate("/practice");
  }

  function jumpToChunk(targetChunkId: string) {
    // 章节导航靠 [data-chunk-id] 节点定位，而那些节点只存在于分段视图——原文/PDF
    // 视图下点了会毫无反应（复审发现的真 bug）。跳转一律先切到分段视图，落到
    // DOM 之后再滚动高亮，这也正是共识里"跳转 → 分段并高亮"的那条规则。
    if (showOriginal) {
      setForcedSections(true);
      setPendingChunk(targetChunkId);
      return;
    }
    scrollToChunk(targetChunkId);
  }

  function openModelsSettings() {
    const next = new URLSearchParams(location.search);
    next.set("settings", "models");
    navigate({ pathname: location.pathname, search: `?${next.toString()}` });
  }

  async function openOcrConfirmation() {
    setOcrPanelOpen(true);
    setOcrError("");
    setOcrNotice("");
    setOcrChecking(true);
    try {
      const status = await api.ocrStatus();
      setOcrCapability(status);
    } catch (reason) {
      setOcrCapability(null);
      setOcrError(userMessageFor(reason, "暂时无法检查 DeepSeek OCR 配置状态。"));
    } finally {
      setOcrChecking(false);
    }
  }

  async function confirmRunOcr() {
    if (!selected || ocrRunning) return;
    setOcrRunning(true);
    setOcrError("");
    setOcrNotice("");
    try {
      const result = await api.runDocumentOcr(selected.document_id, {
        confirmed: true,
        purpose: "rich_layout_recognition",
      });
      setSections(result.sections);
      onSectionsLoaded?.(result.sections);
      setOcrDocOverride(result.document);
      onDocumentUpdated?.(result.document);
      setOcrPanelOpen(false);
      setForcedSections(true);
      const truncatedNote = result.ocr.warnings?.includes("ocr_page_truncated")
        ? "（部分页面内容较长已截断，可对照原文核对）"
        : "";
      const summary = `DeepSeek OCR 已完成：识别 ${result.ocr.page_count} 页，生成 ${result.ocr.chunk_count} 个可检索片段${truncatedNote}。`;
      setOcrNotice(summary);
      notifyInfo(summary);
    } catch (reason) {
      setOcrError(userMessageFor(reason, "DeepSeek OCR 识别失败，原有索引保持不变。"));
    } finally {
      setOcrRunning(false);
    }
  }

  async function generateQuizFromAnchors() {
    if (!selected || !readerAnchors.length || generatingAnchorQuiz) return;
    setGeneratingAnchorQuiz(true);
    setAnchorError("");
    try {
      const result = await api.generateQuizFromNotes({
        anchor_ids: readerAnchors.map((anchor) => anchor.anchor_id),
        document_id: selected.document_id,
        topic: selected.title || selected.source,
        count: Math.min(5, Math.max(2, readerAnchors.length)),
      });
      if (!result.question_ids?.length) {
        notifyInfo("暂未能从当前划线生成巩固题，请稍后再试。");
        return;
      }
      const practice = await api.startPractice(undefined, result.question_ids, "practice");
      navigate(`/practice/${practice.practice_session_id}`);
    } catch (reason) {
      setAnchorError(reason instanceof Error ? reason.message : "暂时无法基于划线生成巩固题。");
    } finally {
      setGeneratingAnchorQuiz(false);
    }
  }

  return (
    <>
      <article className={`reader-article${railOpen ? " has-pinned-toc" : ""}`}>
        {(canShowOriginal || readerView.offerSystemOpen || sections.length > 0 || ocrRecommended) && (
          <div className="reader-view-row">
            {canShowOriginal && (
              <div className="reader-view-switch" role="group" aria-label="阅读视图">
                <button
                  className={effectiveView === "original" ? "active" : ""}
                  onClick={() => chooseView("original")}
                >
                  原文
                </button>
                <button
                  className={effectiveView === "sections" ? "active" : ""}
                  onClick={() => chooseView("sections")}
                >
                  按小节
                </button>
              </div>
            )}
            {sections.length > 0 && (
              <button
                className={`quiet-button reader-toc-button${railOpen ? " active" : ""}`}
                type="button"
                aria-expanded={railOpen}
                title="章节目录（快捷键 ] 打开、[ 或 Esc 关闭）"
                onClick={() => (railOpen ? closeRail() : openRailPanel())}
              >
                <List size={15} />目录
              </button>
            )}
            {ocrRecommended && (
              <button
                className="quiet-button"
                type="button"
                disabled={ocrRunning}
                title="需要用户明确确认后，上传至 DeepSeek 官方 OCR 接口解析扫描件文字"
                onClick={() => void openOcrConfirmation()}
              >
                <ScanText size={15} />{ocrRunning ? "正在 OCR 识别…" : "DeepSeek OCR 识别"}
              </button>
            )}
            {readerView.offerSystemOpen && (
              <button
                className="quiet-button reader-original"
                title="这类格式浏览器无法页内渲染：下载原件，用系统应用打开"
                onClick={() => {
                  const name = (selected.source || "").split("/").pop() || selected.document_id;
                  void downloadDocumentRaw(selected.document_id, name).catch((reason) =>
                    onError?.(reason instanceof Error ? reason.message : "无法取回原件。"),
                  );
                }}
              >
                用系统打开
              </button>
            )}
          </div>
        )}
        {ocrPanelOpen && (
          <section
            className="web-consent-card hitl-card pending"
            data-state={ocrCapability && !ocrCapability.available ? "rejected" : "pending"}
            role="region"
            aria-label="DeepSeek OCR 识别确认"
          >
            <header>
              <span><ScanText size={15} />DeepSeek OCR 云端解析</span>
              <strong className="hitl-status-pill">
                {ocrChecking
                  ? "正在检查配置"
                  : ocrCapability && !ocrCapability.available
                    ? "需先配置 DeepSeek"
                    : "需明确确认后上传"}
              </strong>
            </header>
            {ocrChecking ? (
              <p>正在检查 DeepSeek API Key 与 OCR 可用状态…</p>
            ) : ocrCapability?.available ? (
              <>
                <p>
                  确认后将把原文件上传至 DeepSeek 官方接口（{ocrCapability.endpoint_host}）进行版面与文字识别。
                  原文件不会被修改或删除；识别结果将写入当前资料库检索索引，失败时保持原有索引不变。
                </p>
                <blockquote>
                  {selected.title || selected.source}
                  {selected.extraction_total_units
                    ? ` · 共 ${selected.extraction_total_units} 页${selected.extraction_empty_units ? `（${selected.extraction_empty_units} 页未提取到文字）` : ""}`
                    : ""}
                </blockquote>
              </>
            ) : ocrCapability ? (
              <>
                <p>{ocrCapability.reason}</p>
                {ocrCapability.action && <p>{ocrCapability.action}</p>}
              </>
            ) : null}
            {ocrError && <p className="error-hint" role="alert">{ocrError}</p>}
            <footer>
              <button
                type="button"
                className="quiet-button"
                disabled={ocrRunning}
                onClick={() => setOcrPanelOpen(false)}
              >
                取消
              </button>
              {ocrCapability?.available ? (
                <button
                  type="button"
                  className="primary-button"
                  disabled={ocrRunning || ocrChecking}
                  onClick={() => void confirmRunOcr()}
                >
                  <ScanText size={15} />{ocrRunning ? "正在识别并建立索引…" : "确认并开始识别"}
                </button>
              ) : ocrCapability && !ocrCapability.available ? (
                <button
                  type="button"
                  className="primary-button"
                  onClick={openModelsSettings}
                >
                  去设置 DeepSeek
                </button>
              ) : null}
            </footer>
          </section>
        )}
        {ocrNotice && (
          <div className="reader-citation-bar" role="status">
            <span>{ocrNotice}</span>
            <button type="button" className="icon-button" aria-label="关闭 OCR 提示" onClick={() => setOcrNotice("")}>
              <X size={14} />
            </button>
          </div>
        )}
        {/* W1 E7：我的划线（带"还能不能指到"的现状），点一下回到那一段；W1-RES 一键转个人笔记。 */}
        {(() => {
          const anchorNotePicker = pendingNoteAction ? (
            <div className="reader-anchor-note-picker" role="region" aria-label="选择写入哪条笔记">
              <span>这份资料已有相关笔记，要追加还是新建？</span>
              <div className="reader-anchor-note-options">
                {relatedNotes.map((note) => (
                  <button
                    key={note.id}
                    type="button"
                    className="quiet-button"
                    disabled={savingNote}
                    onClick={() => void commitAppendToNote(note, pendingNoteAction)}
                  >
                    追加到「{note.title}」
                  </button>
                ))}
                <button
                  type="button"
                  className="quiet-button"
                  disabled={savingNote}
                  onClick={() => void commitNewNote(pendingNoteAction)}
                >
                  新建一条笔记
                </button>
                <button
                  type="button"
                  className="quiet-button"
                  disabled={savingNote}
                  onClick={() => setPendingNoteAction(null)}
                >
                  取消
                </button>
              </div>
            </div>
          ) : null;
          return (
            <>
              <ReaderAnchorsPanel
                anchors={readerAnchors}
                onLocate={(anchor) => jumpToChunk(anchorLocateChunkId(anchor))}
                onDelete={(anchor) => void removeAnchor(anchor)}
                onSaveToNote={saveAnchorToNote}
                onSaveAllToNote={saveAllAnchorsToNote}
                onGenerateQuiz={() => void generateQuizFromAnchors()}
                savingNote={savingNote}
                generatingQuiz={generatingAnchorQuiz}
                noteActionSlot={readerAnchors.length > 0 ? anchorNotePicker : undefined}
              />
              {readerAnchors.length === 0 && anchorNotePicker}
            </>
          );
        })()}
        {noteFeedback && (
          <div className="reader-anchor-feedback" role="status">
            <span>{noteFeedback}</span>
            <button type="button" className="quiet-button" onClick={() => navigate("/notes")}>
              去笔记查看
            </button>
            <button type="button" className="icon-button" aria-label="关闭提示" onClick={() => setNoteFeedback("")}>
              <X size={14} />
            </button>
          </div>
        )}
        {anchorError && <p className="error-hint">{anchorError}</p>}
        {arrivedViaCitation && (
          <div className="reader-citation-bar" role="status">
            <span>{citationBarText}</span>
            <button className="quiet-button" type="button" onClick={() => chooseView("original")}>
              看完整原文
            </button>
          </div>
        )}
        <SelectionActionBar
          quote={selectionQuote}
          anchor={selectionAnchor}
          actions={[
            { id: "ask", label: "带到对话", icon: <MessageSquareText size={13} />, primary: true, onClick: askAboutSelection },
            { id: "practice", label: "基于此出题", icon: <BookOpen size={13} />, onClick: createPracticeFromSelection },
            { id: "highlight", label: "划线", icon: <Highlighter size={13} />, onClick: () => void saveAnchorFromSelection() },
            { id: "note", label: "记笔记", icon: <NotebookPen size={13} />, onClick: () => void saveNoteFromSelection() },
            { id: "copy", label: "复制", icon: <Copy size={13} />, onClick: () => void copySelection() },
          ]}
          onClose={clearReaderSelection}
        />
        {detailLoading && !sections.length ? <LoadingState label="正在打开资料…" state="reading" /> : detailError && !sections.length && !showOriginal ? (
          <EmptyState compact title="暂时无法读取文本" description="读取失败；请重试或检查 Bobodan 后端连接。" state="resting" />
        ) : showOriginal ? (
          inlineOriginal === "pdf" ? (
            <div className="reader-pdf">
              <div className="reader-pdf-toolbar">
                <span className="text-faint">{selected.title || selected.source}</span>
                <a
                  className="quiet-button"
                  href={documentRawEmbedUrl(selected.document_id)}
                  target="_blank"
                  rel="noreferrer"
                >
                  在系统打开
                </a>
              </div>
              <p className="text-faint reader-pdf-hint">
                要引用或问 AI，请切到「按小节」——PDF 阅读器里的选区读不到页面。
              </p>
              <iframe
                className="reader-pdf-frame"
                title={selected.title || selected.source}
                src={documentRawEmbedUrl(selected.document_id)}
                style={{ width: "100%", height: "72vh", border: "0" }}
              />
            </div>
          ) : (
          <div className="reader-prose reader-original" onMouseUp={captureSelection}>
            {originalParts.meta && (
              <details className="reader-meta">
                <summary>元数据</summary>
                <pre>{originalParts.meta}</pre>
              </details>
            )}
            {originalParts.body ? (
              <ReactMarkdown
                remarkPlugins={MARKDOWN_REMARK_PLUGINS}
                rehypePlugins={MARKDOWN_REHYPE_PLUGINS}
                components={{
                  a: SafeMarkdownLink,
                  img: ({ src, alt }) => (
                    <img
                      src={documentAssetUrl(selected.document_id, src ?? "")}
                      alt={alt ?? ""}
                      loading="lazy"
                    />
                  ),
                }}
              >
                {normalizeMathDelimiters(originalParts.body)}
              </ReactMarkdown>
            ) : originalError ? (
              <p className="text-faint">{originalError}</p>
            ) : originalLoaded ? (
              <EmptyState compact title="原件没有可显示的文字" description="可以切换到按小节阅读，查看已提取的内容。" state="scanning" />
            ) : (
              <LoadingState label="正在读取原文…" state="reading" />
            )}
          </div>
          )
        ) : sections.length ? <div className={`reader-prose ${detailLoading ? "refreshing" : ""}`} onMouseUp={captureSelection}>{sections.map((section, index) => {
          const previous = index > 0 ? sections[index - 1] : undefined;
          const showHeading = Boolean(section.heading) && section.heading !== previous?.heading;
          return (
            <section className={highlightedChunk === section.chunk_id ? "highlighted" : ""} data-chunk-id={section.chunk_id}
              ref={(element) => {
                // 只对"这次要跳过去的"那一段动手；挂载即命中，不依赖计时器。
                if (element && pendingChunk === section.chunk_id) {
                  setHighlightedChunk(section.chunk_id);
                  element.scrollIntoView({ block: "center", behavior: "smooth" });
                  setPendingChunk(null);
                }
              }} key={section.chunk_id}>
              {showHeading && <h3><MathText text={section.heading || ""} /></h3>}
              <div className="section-location">{section.page_start ? "第 " + section.page_start + " 页" : section.slide_start ? "第 " + section.slide_start + " 页" : "资料片段"}</div>
              <div className="reader-section-prose">
                <ReactMarkdown
                  remarkPlugins={MARKDOWN_REMARK_PLUGINS}
                  rehypePlugins={MARKDOWN_REHYPE_PLUGINS}
                  components={{
                    a: SafeMarkdownLink,
                    // Relative image paths only resolve through our asset
                    // endpoint: parsing kept the markdown, but the file was
                    // never reachable from the browser before.
                    img: ({ src, alt }) => (
                      <img
                        src={documentAssetUrl(selected.document_id, src ?? "")}
                        alt={alt ?? ""}
                        loading="lazy"
                      />
                    ),
                  }}
                >
                  {normalizeMathDelimiters(section.text)}
                </ReactMarkdown>
              </div>
            </section>
          );
        })}</div> : <EmptyState compact title={emptyState.title} description={emptyState.description} state={ocrRecommended ? "scanning" : "resting"} />}

        {selected.collection === "material" && relatedNotes.length > 0 && (
          <div className="reader-related-notes">
            <span><NotebookPen size={14} />相关笔记</span>
            {relatedNotes.map((note) => (
              <div key={note.id}><strong><MathText text={note.title} /></strong><p><MathText text={note.content} /></p><small>更新于 {new Date(note.updated_at).toLocaleString("zh-CN")}</small></div>
            ))}
          </div>
        )}
      </article>
      {/* TASKS_LIBRARY_REWORK task 2: chapter rail (right-edge 64px hover zone).
          The zone only exists while the rail is closed. Because it lands directly
          under the pointer that just closed the rail, onMouseEnter has to ignore
          the hover coming from exactly where the X was (openRail / closeRail).

          2026-09-24：导轨与选区气泡都改从 body 渲染。路由过渡层 `.route-fade` 带
          transform + will-change，会**成为 fixed 元素的包含块** —— 留在页面里时它们
          会以那一层为准定位（实测整体偏下 68px、滚动时还会跟着走），portal 到 body
          才真正贴住视口。 */}
      {createPortal(
        (() => {
          const headingSections = sections.filter((section) => section.heading);
          const renderHeadingItems = () => headingSections.map((section) => {
            const rawHeading = (section.heading || "").trim();
            const docTitle = (selected?.title || "").trim();
            let shortHeading = rawHeading;
            if (docTitle && shortHeading.startsWith(`${docTitle} > `)) {
              shortHeading = shortHeading.slice(docTitle.length + 3).trim();
            } else if (shortHeading.includes(" > ")) {
              const parts = shortHeading.split(" > ").map((p) => p.trim()).filter(Boolean);
              if (parts.length > 1) shortHeading = parts.slice(1).join(" · ");
            }
            return (
              <button
                key={section.chunk_id}
                data-rail-chunk={section.chunk_id}
                title={rawHeading}
                className={activeChunkId === section.chunk_id ? "active" : ""}
                onClick={() => {
                  jumpToChunk(section.chunk_id);
                  setTickHoverOpen(false);
                }}
              >
                <MathText text={shortHeading || rawHeading} />
              </button>
            );
          });

          if (railOpen) {
            return (
              <aside
                className="chapter-rail is-pinned"
                aria-label="章节目录"
                style={{ top: railTop, maxHeight: `calc(100vh - ${railTop + 16}px)` }}
              >
                <header>
                  <span>章节</span>
                  <button className="icon-button" aria-label="关闭目录" onClick={() => closeRail()}><X size={14} /></button>
                </header>
                <div ref={railListRef}>
                  {headingSections.length ? renderHeadingItems() : <p className="text-faint">暂无章节标题。</p>}
                </div>
              </aside>
            );
          }

          if (!headingSections.length) return null;
          return (
            <div
              className={`chapter-tick-rail${tickHoverOpen ? " is-hovered" : ""}`}
              style={{ top: railTop, maxHeight: `calc(100vh - ${railTop + 40}px)` }}
              onMouseEnter={() => {
                setActiveChunkId(currentSectionChunkId());
                setTickHoverOpen(true);
              }}
              onMouseLeave={() => setTickHoverOpen(false)}
            >
              <div className="chapter-tick-marks" aria-hidden="true">
                {headingSections.slice(0, 24).map((section) => (
                  <span
                    key={section.chunk_id}
                    className={`chapter-tick-mark${activeChunkId === section.chunk_id ? " active" : ""}`}
                  />
                ))}
              </div>
              {tickHoverOpen && (
                <aside className="chapter-rail-hover-card" aria-label="快速章节目录">
                  <header>
                    <span>章节</span>
                    <button
                      className="text-link"
                      type="button"
                      onClick={() => {
                        setTickHoverOpen(false);
                        openRailPanel();
                      }}
                    >
                      固定目录
                    </button>
                  </header>
                  <div>{renderHeadingItems()}</div>
                </aside>
              )}
            </div>
          );
        })(),
        document.body,
      )}
    </>
  );
}
