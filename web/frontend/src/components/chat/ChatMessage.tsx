import { AlertTriangle, Check, CircleAlert, Copy, FileText, MessageCircle, NotebookPen, WrapText } from "lucide-react";
import { isValidElement, memo, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import ReactMarkdown, { defaultUrlTransform, type Components } from "react-markdown";
import { Link, useLocation } from "react-router-dom";
import type { PluggableList } from "unified";

import type { ProcessBrandState } from "../../hooks/useChatStream";
import { buildFollowUpSuggestions } from "../../lib/chatFollowUps";
import { remarkCitations, type CitationTarget } from "../../lib/citations";
import { readerLocation } from "../../lib/documentLinks";
import { getOrComputeDerived, splitMarkdownBlocks } from "../../lib/markdownBlocks";
import { SafeMarkdownLink } from "../../lib/markdownLinks";
import { MARKDOWN_REHYPE_PLUGINS, MARKDOWN_REMARK_PLUGINS, normalizeMathDelimiters } from "../../lib/markdownMath";
import { BobodanProcess, PersonalizationChip, RunSummary } from "../../pages/chat/chatPrimitives";
import { useUiStore } from "../../stores/uiStore";
import type { Attribution, ChatArtifact, ChatMessage, KnowledgeContextArtifact, RunSummaryArtifact, SourceRef } from "../../types";
import { BlockErrorBoundary } from "../../ui";
import { AttributionBadges } from "../common";
import { ProcessFoldBlock } from "../ProcessFoldBlock";
import { AnswerActions, AnswerFailure } from "./ChatActions";

type ChatReference = NonNullable<ChatMessage["references"]>[number];

/** Chat 的 Message 层（W-F7）：一条消息怎么渲染，只决定这里。 */
export function UserMessage({ message, onOpenReference }: {
  message: ChatMessage;
  onOpenReference: (reference: ChatReference) => void;
}) {
  const images = (message.attachments || []).filter((item) => item.type === "image" && item.data_url);
  const files = (message.attachments || []).filter((item) => item.type === "file");
  return <div className="user-message-wrap">
    {images.length > 0 && (
      <div className="message-images">
        {images.map((item, idx) => (
          <a key={`${item.name}:${idx}`} href={item.data_url} target="_blank" rel="noreferrer" title={item.name}>
            <img src={item.data_url} alt={item.name} />
          </a>
        ))}
      </div>
    )}
    {message.content && <div className="user-message">{message.content}</div>}
    {(files.length > 0 || Boolean(message.references?.length)) && (
      <div className="message-references">
        {files.map((item, idx) => (
          <span className="message-file-chip" key={`${item.name}:${idx}`} title={item.truncated ? `${item.name}（已截取前段正文）` : item.name}>
            <FileText size={12} />
            <span>{item.name}</span>
            {item.char_count ? <small>{item.char_count >= 1000 ? `${(item.char_count / 1000).toFixed(1)}k 字` : `${item.char_count} 字`}</small> : null}
          </span>
        ))}
        {message.references?.map((reference) => (
          <button type="button" key={reference.type + ":" + reference.id} onClick={() => onOpenReference(reference)}>
            {reference.type === "document"
              ? <FileText size={12} />
              : reference.type === "note"
                ? <NotebookPen size={12} />
                : reference.type === "mistake"
                  ? <CircleAlert size={12} />
                  : <MessageCircle size={12} />}
            <span>{reference.title}</span>
            <small>
              {reference.type === "document"
                ? (reference.collection === "wiki" ? "Wiki" : "资料")
                : reference.type === "note"
                  ? "笔记"
                  : reference.type === "mistake"
                    ? "错题"
                    : "会话"}
            </small>
          </button>
        ))}
      </div>
    )}
  </div>;
}

/** 合并单条消息内多次概念检索产生的重复 knowledge_context 卡片，并过滤空卡片。 */
export function normalizeMessageArtifacts(artifacts: ChatArtifact[] | undefined): ChatArtifact[] {
  if (!artifacts?.length) return [];
  const result: ChatArtifact[] = [];
  let mergedIndex = -1;
  let mergedContext: KnowledgeContextArtifact | null = null;
  const mergedRelationships: NonNullable<KnowledgeContextArtifact["context"]["relationships"]> = [];
  const seenConcepts = new Set<string>();
  const seenRels = new Set<string>();

  for (const artifact of artifacts) {
    if (artifact.type !== "knowledge_context") {
      result.push(artifact);
      continue;
    }
    const ctx = artifact.context;
    const concepts = ctx?.concepts || [];
    const relationships = ctx?.relationships || [];
    if (!concepts.length && !relationships.length && !ctx?.root) continue;

    if (!mergedContext) {
      mergedContext = {
        ...artifact,
        context: {
          ...ctx,
          concepts: [],
          relationships: mergedRelationships,
        },
      };
      mergedIndex = result.length;
      result.push(mergedContext);
    } else if (!mergedContext.context.root && ctx.root) {
      mergedContext.context.root = ctx.root;
    }

    for (const concept of concepts) {
      if (!seenConcepts.has(concept.concept_id)) {
        seenConcepts.add(concept.concept_id);
        mergedContext.context.concepts.push(concept);
      }
    }
    for (const relation of relationships) {
      const key = relation.rel_id || `${relation.from_id}|${relation.rel_type}|${relation.to_id}`;
      if (!seenRels.has(key)) {
        seenRels.add(key);
        mergedRelationships.push(relation);
      }
    }
  }

  if (mergedContext && mergedIndex >= 0) {
    const hasContent = mergedRelationships.length > 0 || mergedContext.context.concepts.length > 0;
    if (!hasContent) result.splice(mergedIndex, 1);
  }
  return result;
}

export function AssistantMessage({ message, index, isLatest = false, assistantName, status, brandState, sending, error, onPreparePractice, onSaveNote, onFollowUp, onRetry, renderArtifact, onOpenSources, onOpenCitation }: {
  message: ChatMessage;
  index: number;
  isLatest?: boolean;
  assistantName: string;
  status: string | null;
  brandState: ProcessBrandState;
  sending: boolean;
  error: string;
  onPreparePractice: (index: number) => void;
  onSaveNote?: (index: number) => void;
  onFollowUp?: (prompt: string) => void;
  onRetry: (index: number, retryFailed?: boolean) => void;
  renderArtifact: (artifact: ChatArtifact) => React.ReactNode;
  onOpenSources: (attribution: Attribution) => void;
  onOpenCitation?: (source: SourceRef) => void;
}) {
  const visibleArtifacts = useMemo(
    () => getOrComputeDerived(message, "visibleArtifacts", () => normalizeMessageArtifacts(message.artifacts)),
    [message],
  );
  const runSummaryArtifact = useMemo(
    () => getOrComputeDerived(
      message,
      "runSummary",
      () => message.artifacts?.find((artifact): artifact is RunSummaryArtifact => artifact.type === "run_summary"),
    ),
    [message],
  );
  const followUps = useMemo(
    () => (isLatest && onFollowUp
      ? getOrComputeDerived(message, "followUps", () => buildFollowUpSuggestions(message))
      : []),
    [isLatest, message, onFollowUp],
  );
  return <article className={`assistant-message ${isLatest ? "is-latest" : "is-history"} ${message.failed ? "failed" : ""}`}>
    <div className="assistant-heading"><img src={message.failed ? "/assets/brand/expressions/bobodan-expression-curious.webp" : "/assets/brand/expressions/bobodan-expression-neutral.webp"} alt="" /><span>{assistantName}</span></div>
    {message.pending && status && <BobodanProcess state={brandState} detail={status} />}
    {!message.pending && runSummaryArtifact && <RunSummary artifact={runSummaryArtifact} />}
    {!message.pending && !runSummaryArtifact && message.process?.length ? <ProcessFoldBlock steps={message.process} /> : null}
    <BlockErrorBoundary><div className="answer-prose" data-selectable-answer={message.pending ? undefined : "true"}><AnswerMarkdown attribution={message.attribution} onOpenCitation={onOpenCitation} isStreaming={Boolean(message.pending)} content={message.content || (message.pending ? "正在整理回答…" : message.failed ? "回答没有完成。" : "本轮没有生成可显示的内容。")} /></div></BlockErrorBoundary>
    {visibleArtifacts.map((artifact) => <BlockErrorBoundary key={artifact.artifact_id}>{renderArtifact(artifact)}</BlockErrorBoundary>)}
    {!message.pending && (message.attribution?.support_warnings?.length ?? 0) > 0 && (
      <details className="citation-support-warning">
        <summary>
          <AlertTriangle size={14} />
          <span>部分引用断言与原文可能存在偏差，请核对原文（{message.attribution!.support_warnings!.length}）</span>
        </summary>
        <ul className="citation-support-warning-list">
          {message.attribution!.support_warnings!.map((warning, wIdx) => (
            <li key={`${warning.cite_label}:${warning.reason_code}:${wIdx}`} className="citation-support-warning-item">
              <div className="citation-support-warning-reason">
                <strong>[{warning.cite_label}]{warning.source_title ? ` ${warning.source_title}` : ""}</strong>
                <span>{warning.reason}</span>
              </div>
              <p>{warning.claim}</p>
              {warning.evidence_excerpt && (
                <small className="citation-support-warning-excerpt">原文片段：{warning.evidence_excerpt}</small>
              )}
            </li>
          ))}
        </ul>
      </details>
    )}
    <AttributionBadges attribution={message.attribution} onOpenSources={onOpenSources} />
    <PersonalizationChip references={message.personalization} />
    {!message.pending && !message.failed && message.content && !message.artifacts?.some((artifact) => artifact.type === "practice_ready") && (
      <AnswerActions
        content={message.content}
        onPreparePractice={() => onPreparePractice(index)}
        onSaveNote={onSaveNote ? () => onSaveNote(index) : undefined}
        followUps={followUps}
        disabled={sending}
        onFollowUp={onFollowUp}
      />
    )}
    {message.failed && <AnswerFailure message={error || "AI 连接暂时不可用，请稍后重试。"} disabled={sending} onRetry={() => onRetry(index, true)} />}
    {message.stopped && <AnswerFailure message="回答已停止，只生成了部分内容。" disabled={sending} onRetry={() => onRetry(index)} />}
  </article>;
}

/** 正文 Markdown：把 [Sxxxxxx] 引用标签换成可点的序号，点了落到原文片段或网页快照。 */
const answerUrlTransform = (url: string, key: string) => (key === "href" && url.startsWith("cite:") ? url : defaultUrlTransform(url));

/** Sticky code-block wrapper with language label, Wrap toggle, and trailing-newline-stripped Copy. */
function extractCodeInfo(children: ReactNode): { lang: string; text: string } {
  if (!isValidElement(children)) {
    return { lang: "代码", text: String(children ?? "").replace(/\n$/, "") };
  }
  const props = children.props as { className?: string; children?: ReactNode };
  const langMatch = /language-([a-zA-Z0-9_+-]+)/.exec(props.className || "");
  const raw = Array.isArray(props.children) ? props.children.join("") : String(props.children ?? "");
  return { lang: langMatch?.[1] || "代码", text: raw.replace(/\n$/, "") };
}

function CodeBlockPre({ children }: { children?: ReactNode }) {
  const [copied, setCopied] = useState(false);
  const [wrap, setWrap] = useState(false);
  const timerRef = useRef<number | null>(null);
  const { lang, text } = extractCodeInfo(children);

  useEffect(() => () => {
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
  }, []);

  async function handleCopy() {
    if (!text) return;
    try {
      await navigator.clipboard?.writeText(text);
      setCopied(true);
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className={`code-block-shell${wrap ? " is-wrapped" : ""}`}>
      <div className="code-block-header">
        <span className="code-block-lang">{lang}</span>
        <div className="code-block-actions">
          <button
            type="button"
            className={`code-block-btn${wrap ? " active" : ""}`}
            aria-pressed={wrap}
            aria-label={wrap ? "取消自动换行" : "自动换行"}
            onClick={() => setWrap((current) => !current)}
          >
            <WrapText size={13} />
            <span>{wrap ? "不换行" : "换行"}</span>
          </button>
          <button
            type="button"
            className={`code-block-btn haptic-settle${copied ? " mc-copy-sweep" : ""}`}
            aria-label={copied ? "已复制代码" : "复制代码"}
            onClick={() => void handleCopy()}
          >
            <span className="action-icon-slot" data-active={copied ? "alt" : "base"}>
              <Copy size={13} className="action-icon-base" />
              <Check size={13} className="action-icon-alt" />
            </span>
            <span>{copied ? "已复制" : "复制"}</span>
          </button>
        </div>
      </div>
      <pre>{children}</pre>
    </div>
  );
}

const AnswerMarkdownBlock = memo(function AnswerMarkdownBlock({
  block,
  sources,
  onOpenCitation,
  streamTail = false,
}: {
  block: string;
  sources?: SourceRef[];
  onOpenCitation?: (source: SourceRef) => void;
  streamTail?: boolean;
}) {
  const targets = useMemo(() => new Map<string, CitationTarget>(), []);
  const remarkPlugins = useMemo<PluggableList>(() => [
    ...MARKDOWN_REMARK_PLUGINS,
    [remarkCitations, { sources, targets }],
  ], [sources, targets]);
  const components = useMemo<Components>(() => ({
    pre: ({ children }) => <CodeBlockPre>{children}</CodeBlockPre>,
    a: ({ href, children, ...rest }) => {
      if (href?.startsWith("cite:")) {
        const target = targets.get(href.slice(5));
        return target ? <CitationMark target={target} onOpenCitation={onOpenCitation} /> : <>{children}</>;
      }
      return <SafeMarkdownLink {...rest} href={href}>{children}</SafeMarkdownLink>;
    },
  }), [targets, onOpenCitation]);
  const content = (
    <ReactMarkdown
      remarkPlugins={remarkPlugins}
      rehypePlugins={MARKDOWN_REHYPE_PLUGINS}
      urlTransform={answerUrlTransform}
      components={components}
    >
      {block}
    </ReactMarkdown>
  );
  return streamTail ? <div className="hana-stream-tail-in">{content}</div> : content;
});

const AnswerMarkdown = memo(function AnswerMarkdown({
  content,
  attribution,
  onOpenCitation,
  isStreaming = false,
}: {
  content: string;
  attribution?: Attribution;
  onOpenCitation?: (source: SourceRef) => void;
  isStreaming?: boolean;
}) {
  const normalizedContent = useMemo(() => normalizeMathDelimiters(content), [content]);
  // Wave C1: top-level block freeze — completed blocks 0..N-2 stay memoized while only the
  // trailing block re-parses during token streaming; keys never include isStreaming.
  const blocks = useMemo(() => splitMarkdownBlocks(normalizedContent), [normalizedContent]);
  const sources = attribution?.sources;
  if (blocks.length <= 1) {
    return (
      <AnswerMarkdownBlock
        block={blocks[0] ?? normalizedContent}
        sources={sources}
        onOpenCitation={onOpenCitation}
        streamTail={isStreaming}
      />
    );
  }
  return (
    <>
      {blocks.map((block, idx) => (
        <AnswerMarkdownBlock
          key={idx}
          block={block}
          sources={sources}
          onOpenCitation={onOpenCitation}
          streamTail={isStreaming && idx === blocks.length - 1}
        />
      ))}
    </>
  );
});

function CitationMark({ target, onOpenCitation }: { target: CitationTarget; onOpenCitation?: (source: SourceRef) => void }) {
  const routerLocation = useLocation();
  const lastChatSessionTitle = useUiStore((state) => state.lastChatSessionTitle);
  const { source, index } = target;
  const location = source.heading || (source.page ? `第 ${source.page} 页` : source.slide ? `第 ${source.slide} 页` : "");
  const title = source.title + (location ? " · " + location : "");
  const label = `来源 ${index}：${title}`;
  const reader = source.source_type === "local" ? readerLocation(source) : null;
  const returnState = routerLocation.pathname.startsWith("/chat/")
    ? {
        returnTo: routerLocation.pathname + routerLocation.search,
        returnLabel: lastChatSessionTitle ? `返回对话 · ${lastChatSessionTitle}` : "返回刚才的对话",
      }
    : undefined;
  if (reader && onOpenCitation && source.document_id) {
    return (
      <button
        type="button"
        className="citation-mark"
        title={`${title}（点击右侧分栏查看原文）`}
        aria-label={label}
        onClick={() => onOpenCitation(source)}
      >
        {index}
      </button>
    );
  }
  if (reader) return <Link className="citation-mark" to={reader} state={returnState} title={title} aria-label={label}>{index}</Link>;
  if (source.url) return <a className="citation-mark" href={source.url} target="_blank" rel="noreferrer" title={title} aria-label={label}>{index}</a>;
  return <span className="citation-mark" title={title} aria-label={label}>{index}</span>;
}
