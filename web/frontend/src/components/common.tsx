import { readerLocation } from "../lib/documentLinks";
import { useState, type ButtonHTMLAttributes, type ReactNode, type SyntheticEvent } from "react";
import { ExternalLink, FileText, LoaderCircle, SearchX } from "lucide-react";
import { Link } from "react-router-dom";

import { api } from "../lib/api";
import { errorHint } from "../lib/errorHints";
import type { Attribution, SourceRef } from "../types";

export function IconButton({ label, className = "", ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return <button className={`icon-button ${className}`} aria-label={label} title={label} {...props} />;
}

export function IconBox({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <span className={`ui-icon-box ${className}`.trim()} aria-hidden="true">{children}</span>;
}

/**
 * Inline status line. Pass a `state` to get theBobodan-branded variant used
 * by running surfaces (DESIGN.md §9) — callers previously hand-rolled the
 * same combination as `.illustrated-loading`.
 */
export function LoadingState({ label = "正在整理…", state }: { label?: string; state?: BrandState }) {
  const line = (
    <div className="state-line" role="status">
      <LoaderCircle className="spin" size={17} />
      <span>{label}</span>
    </div>
  );
  return state ? (
    <div className="empty-state compact" role="status">
      <BrandIllustration state={state} size={62} />
      {line}
    </div>
  ) : line;
}

export type BrandState =
  | "ready"
  | "thinking"
  | "reading"
  | "writing"
  | "listening"
  | "resting"
  | "celebrating"
  | "scanning"
  | "exploring"
  | "journaling"
  | "encouraging";

export function BrandIllustration({ state, size = 72, alt = "" }: { state: BrandState; size?: number; alt?: string }) {
  return <img className="brand-illustration" src={`/assets/brand/states/bobodan-state-${state}.webp`} width={size} height={size} alt={alt} />;
}

export function ErrorNotice({ message, code, action }: { message: string; code?: string; action?: ReactNode }) {
  // W1 E1：有结构化 code 时补一句**下一步**（可重试 / 去设置 / 重新接入资料库）。
  const hint = errorHint(code);
  return (
    <div className="error-notice" role="alert">
      <img className="brand-expression" src="/assets/brand/expressions/bobodan-expression-curious.webp" width="38" height="38" alt="" />
      <div>
        <strong>没有顺利完成</strong>
        <p>{message}</p>
        {hint && <p className="error-hint">{hint}</p>}
      </div>
      {action}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
  compact = false,
  state,
}: {
  title: string;
  description: string;
  action?: ReactNode;
  compact?: boolean;
  state?: BrandState;
}) {
  return (
    <div className={`empty-state ${compact ? "compact" : ""}`}>
      {state ? <BrandIllustration state={state} size={compact ? 62 : 92} /> : <SearchX size={22} />}
      <h2>{title}</h2>
      <p>{description}</p>
      {action}
    </div>
  );
}

const attributionLabels: Record<string, string> = {
  local: "本地资料",
  local_extension: "本地扩展",
  personal_note: "个人笔记",
  web: "网页来源",
  ai: "AI 补充",
  unverified: "待核实",
  mixed: "混合来源",
};

export function cleanSourceTitle(title: string): string {
  const stripped = title
    .replace(/^(?:raw|course)\/inbox\//iu, "")
    .replace(/^inbox\//iu, "")
    .trim();
  const tail = stripped.split(/[\\/]/).pop() || stripped;
  return tail || title;
}

interface WebSourceDetail {
  final_url: string;
  title: string;
  domain: string;
  excerpt: string;
  accessed_at: string;
  reader: "direct" | "jina";
}

function WebSourceBadge({ source, label }: { source: SourceRef; label: string }) {
  const [detail, setDetail] = useState<WebSourceDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const metadata = [
    source.domain,
    source.accessed_at ? new Date(source.accessed_at).toLocaleString("zh-CN") : "",
    source.reader === "jina" ? "Jina Reader 后备" : source.reader === "direct" ? "直接读取" : "",
  ].filter(Boolean).join(" · ");

  async function loadDetail(event: SyntheticEvent<HTMLDetailsElement>) {
    if (!event.currentTarget.open || detail || loading || !source.snapshot_id) return;
    setLoading(true);
    setError("");
    try {
      const result = await api.webSource(source.snapshot_id);
      setDetail(result.source as unknown as WebSourceDetail);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "暂时无法读取证据快照。" );
    } finally {
      setLoading(false);
    }
  }

  return <details className="web-source-detail" onToggle={(event) => void loadDetail(event)}>
    <summary className="source-chip web" title={metadata}>
      <ExternalLink size={14} /><span>{label} · {source.title}</span>
    </summary>
    <section>
      <header><strong>{detail?.title || source.title}</strong><small>{metadata}</small></header>
      {loading ? <p>正在读取当时保存的引用片段…</p> : error ? <p>{error}</p> : <blockquote>{detail?.excerpt || "暂无可显示的引用片段。"}</blockquote>}
      {(detail?.final_url || source.url) && <a href={detail?.final_url || source.url || "#"} target="_blank" rel="noreferrer">打开原网页<ExternalLink size={13} /></a>}
    </section>
  </details>;
}

export function AttributionBadges({ attribution, onOpenSources }: { attribution?: Attribution; onOpenSources?: (attribution: Attribution) => void }) {
  if (!attribution) return null;
  const groups = groupAttributionSources(attribution.sources);
  // A mixed answer must not hide its web sources behind two local groups.
  const orderedGroups = attribution.kind === "mixed"
    ? [...groups].sort((left, right) => Number(right.sources.some((source) => source.source_type === "web")) - Number(left.sources.some((source) => source.source_type === "web")))
    : groups;
  const visibleGroups = orderedGroups.slice(0, 2);
  return (
    <div className="source-row" aria-label="回答来源">
      {visibleGroups.length > 0 && (onOpenSources ? (
        <button className="source-summary-pill" type="button" title="展开全部引用来源" onClick={() => onOpenSources(attribution)}>
          共 {groups.length} 份来源
        </button>
      ) : (
        <span className="source-summary-pill">共 {groups.length} 份来源</span>
      ))}
      {visibleGroups.length ? visibleGroups.map((group) => {
        const source = group.sources[0];
        const location = source.heading || (source.page ? `第 ${source.page} 页` : source.slide ? `第 ${source.slide} 页` : "");
        const sourceLabel = source.wiki_type === "note" || (source as { collection?: string }).collection === "personal_note"
          ? "个人笔记"
          : source.collection === "wiki"
            ? "Wiki"
            : source.source_type === "web"
              ? "网页来源"
              : attribution.kind === "mixed"
                ? "本地资料"
                : attributionLabels[attribution.kind] || "本地资料";
        const chipKind = attribution.kind === "mixed" ? (source.source_type === "web" ? "web" : "local") : attribution.kind;
        const sourceDetail = location;
        const displayTitle = source.source_type === "web" ? group.title : cleanSourceTitle(group.title);
        const content = <>{source.source_type === "web" ? <ExternalLink size={14} /> : <FileText size={14} />}<span>{sourceLabel} · {displayTitle}</span>{group.sources.length > 1 && <small>命中 {group.sources.length} 处</small>}</>;
        if (source.source_type === "web" && source.snapshot_id) return <WebSourceBadge source={source} label={sourceLabel} key={source.source_id} />;
        if (source.url) return <a className={`source-chip ${chipKind}`} href={source.url} target="_blank" rel="noreferrer" title={sourceDetail} key={source.source_id}>{content}</a>;
        if (source.document_id) {
          if (onOpenSources) return <button className={`source-chip ${chipKind}`} type="button" title="查看全部引用位置" onClick={() => onOpenSources(attribution)} key={group.key}>{content}</button>;
          const target = readerLocation(source) || "/library?collection=material";
          return <Link className={`source-chip ${chipKind}`} title={`打开资料${location ? ` · ${location}` : ""}`} to={target} key={group.key}>{content}</Link>;
        }
        return <span className={`source-chip ${chipKind}`} title={location} key={group.key}>{content}</span>;
      }) : <span className={`source-chip ${attribution.kind}`}>{attribution.status === "no_hit" ? "资料库未找到直接依据" : attributionLabels[attribution.kind]}</span>}
      {groups.length > 2 && (onOpenSources
        ? <button className="source-more" type="button" onClick={() => onOpenSources(attribution)}>+{groups.length - 2}</button>
        : <span className="source-more">+{groups.length - 2}</span>)}
    </div>
  );
}

export interface AttributionSourceGroup {
  key: string;
  title: string;
  sources: SourceRef[];
}

export function groupAttributionSources(sources: SourceRef[]): AttributionSourceGroup[] {
  const groups = new Map<string, AttributionSourceGroup>();
  for (const source of sources) {
    const key = source.document_id || source.url || `${source.source_type}:${source.title}`;
    const existing = groups.get(key);
    if (existing) existing.sources.push(source);
    else groups.set(key, { key, title: source.title, sources: [source] });
  }
  return Array.from(groups.values());
}

export function formatRelativeDate(value?: string) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const diff = Date.now() - date.getTime();
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  return date.toLocaleDateString("zh-CN", { month: "short", day: "numeric" });
}

export function formatSessionTime(value?: string) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const sameDay = date.toDateString() === now.toDateString();
  return sameDay
    ? date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })
    : date.toLocaleDateString("zh-CN", { month: "short", day: "numeric" });
}

export function textValue(record: Record<string, unknown>, keys: string[], fallback: string) {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return fallback;
}
