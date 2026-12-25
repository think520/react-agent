import { useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen, FileText, GraduationCap, MessageCircle, Network,
  NotebookPen, Plus, RotateCcw, Search, Settings, X,
} from "lucide-react";

import { api } from "../lib/api";
import { readerLocation } from "../lib/documentLinks";
import type { ChatSessionSummary, DocumentSummary, PersonalKnowledgeItem } from "../types";
import { Modal } from "../ui/Modal";
import { IconButton } from "./common";

const RECENT_SESSIONS_KEY = "bobodan:recent-sessions";
const MAX_RECENT_SESSIONS = 8;

export function recordRecentSession(sessionId: string): void {
  if (!sessionId) return;
  try {
    const raw = localStorage.getItem(RECENT_SESSIONS_KEY);
    const prev = raw ? (JSON.parse(raw) as string[]) : [];
    const next = [sessionId, ...prev.filter((id) => id !== sessionId)].slice(0, MAX_RECENT_SESSIONS);
    localStorage.setItem(RECENT_SESSIONS_KEY, JSON.stringify(next));
  } catch {
    // ignore storage errors
  }
}

export function readRecentSessions(): string[] {
  try {
    const raw = localStorage.getItem(RECENT_SESSIONS_KEY);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

interface PaletteItem {
  id: string;
  group: string;
  title: string;
  subtitle?: string;
  icon: "session" | "doc" | "note" | "new" | "practice" | "review" | "map" | "library" | "settings";
  onSelect: () => void;
}

interface CommandPaletteProps {
  sessions: ChatSessionSummary[];
  documents: DocumentSummary[];
  activeSessionId?: string;
  onNavigate: (path: string) => void;
  onNewChat: () => void;
  onOpenSettings: () => void;
  onClose: () => void;
}

function renderPaletteIcon(kind: PaletteItem["icon"]) {
  switch (kind) {
    case "session": return <MessageCircle size={15} />;
    case "doc": return <FileText size={15} />;
    case "note": return <NotebookPen size={15} />;
    case "new": return <Plus size={15} />;
    case "practice": return <GraduationCap size={15} />;
    case "review": return <RotateCcw size={15} />;
    case "map": return <Network size={15} />;
    case "library": return <BookOpen size={15} />;
    case "settings": return <Settings size={15} />;
  }
}

/**
 * Global quick switcher (Ctrl/⌘K) modeled on Alma's palette + recent-5 instant jump.
 * Empty query lists recent conversations first (excluding current) so Ctrl+K -> Enter
 * jumps straight back to the previous study session.
 */
export function CommandPalette({
  sessions,
  documents,
  activeSessionId,
  onNavigate,
  onNewChat,
  onOpenSettings,
  onClose,
}: CommandPaletteProps) {
  const [rawQuery, setRawQuery] = useState("");
  const [query, setQuery] = useState("");
  const [notes, setNotes] = useState<PersonalKnowledgeItem[]>([]);
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
    let cancelled = false;
    void api.memoryKnowledge("all", "")
      .then((res) => { if (!cancelled) setNotes(res.items || []); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(rawQuery.trim().toLocaleLowerCase()), 150);
    return () => window.clearTimeout(timer);
  }, [rawQuery]);

  const items = useMemo<PaletteItem[]>(() => {
    const quickActions: PaletteItem[] = [
      {
        id: "act:new",
        group: "快捷动作",
        title: "开始新对话",
        subtitle: "Ctrl / ⌘ N",
        icon: "new",
        onSelect: () => { onClose(); onNewChat(); },
      },
      {
        id: "act:practice",
        group: "快捷动作",
        title: "进入练习与题库",
        subtitle: "/practice",
        icon: "practice",
        onSelect: () => { onClose(); onNavigate("/practice"); },
      },
      {
        id: "act:review",
        group: "快捷动作",
        title: "今日复习",
        subtitle: "/review",
        icon: "review",
        onSelect: () => { onClose(); onNavigate("/review"); },
      },
      {
        id: "act:notes",
        group: "快捷动作",
        title: "我的笔记",
        subtitle: "/notes",
        icon: "note",
        onSelect: () => { onClose(); onNavigate("/notes"); },
      },
      {
        id: "act:map",
        group: "快捷动作",
        title: "知识地图",
        subtitle: "/knowledge-map",
        icon: "map",
        onSelect: () => { onClose(); onNavigate("/knowledge-map"); },
      },
      {
        id: "act:library",
        group: "快捷动作",
        title: "资料库",
        subtitle: "/library",
        icon: "library",
        onSelect: () => { onClose(); onNavigate("/library"); },
      },
      {
        id: "act:settings",
        group: "快捷动作",
        title: "打开设置中心",
        subtitle: "模型、主题、检索与备份",
        icon: "settings",
        onSelect: () => { onClose(); onOpenSettings(); },
      },
    ];

    const sessionById = new Map(sessions.map((s) => [s.chat_session_id, s]));
    const recentIds = readRecentSessions();
    const orderedRecent: ChatSessionSummary[] = [];
    for (const id of recentIds) {
      const found = sessionById.get(id);
      if (found && found.chat_session_id !== activeSessionId) orderedRecent.push(found);
    }
    for (const s of sessions) {
      if (s.chat_session_id === activeSessionId) continue;
      if (!orderedRecent.some((item) => item.chat_session_id === s.chat_session_id)) {
        orderedRecent.push(s);
      }
    }

    if (!query) {
      const recentItems: PaletteItem[] = orderedRecent.slice(0, 5).map((s) => ({
        id: `session:${s.chat_session_id}`,
        group: "最近对话（回车秒回）",
        title: s.name || "未命名对话",
        subtitle: `${s.message_count} 条消息`,
        icon: "session",
        onSelect: () => { onClose(); onNavigate(`/chat/${encodeURIComponent(s.chat_session_id)}`); },
      }));
      return [...recentItems, ...quickActions];
    }

    const result: PaletteItem[] = [];
    for (const s of sessions) {
      if ((s.name || "").toLocaleLowerCase().includes(query)) {
        result.push({
          id: `session:${s.chat_session_id}`,
          group: "对话",
          title: s.name || "未命名对话",
          subtitle: `${s.message_count} 条消息`,
          icon: "session",
          onSelect: () => { onClose(); onNavigate(`/chat/${encodeURIComponent(s.chat_session_id)}`); },
        });
      }
      if (result.length >= 6) break;
    }

    let docCount = 0;
    for (const doc of documents) {
      if (`${doc.title} ${doc.source}`.toLocaleLowerCase().includes(query)) {
        const target = readerLocation({ document_id: doc.document_id, collection: "material" }) || "/library";
        result.push({
          id: `doc:${doc.document_id}`,
          group: "资料库文档",
          title: doc.title,
          subtitle: doc.source,
          icon: "doc",
          onSelect: () => { onClose(); onNavigate(target); },
        });
        docCount += 1;
        if (docCount >= 6) break;
      }
    }

    let noteCount = 0;
    for (const note of notes) {
      if (`${note.title} ${note.content}`.toLocaleLowerCase().includes(query)) {
        result.push({
          id: `note:${note.id}`,
          group: "我的笔记",
          title: note.title,
          subtitle: note.content.replace(/\s+/g, " ").slice(0, 48),
          icon: "note",
          onSelect: () => { onClose(); onNavigate("/notes"); },
        });
        noteCount += 1;
        if (noteCount >= 5) break;
      }
    }

    for (const act of quickActions) {
      if (`${act.title} ${act.subtitle || ""}`.toLocaleLowerCase().includes(query)) {
        result.push(act);
      }
    }
    return result;
  }, [activeSessionId, documents, notes, onClose, onNavigate, onNewChat, onOpenSettings, query, sessions]);

  const safeIndex = items.length ? Math.min(activeIndex, items.length - 1) : 0;

  function handleKeyDown(event: React.KeyboardEvent) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (items.length) setActiveIndex((current) => (current + 1) % items.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (items.length) setActiveIndex((current) => (current - 1 + items.length) % items.length);
    } else if (event.key === "Enter" && items[safeIndex]) {
      event.preventDefault();
      items[safeIndex].onSelect();
    }
  }

  let currentGroup = "";
  return (
    <Modal onClose={onClose} ariaLabel="快速切换器" className="command-palette-dialog">
      <div className="command-palette-search">
        <Search size={16} aria-hidden="true" />
        <input
          ref={inputRef}
          value={rawQuery}
          placeholder="切换最近对话、搜索资料与笔记，或执行学习动作…"
          aria-label="快速切换搜索"
          onChange={(event) => { setRawQuery(event.target.value); setActiveIndex(0); }}
          onKeyDown={handleKeyDown}
        />
        <IconButton label="关闭快速切换器" onClick={onClose}><X size={16} /></IconButton>
      </div>
      <div className="command-palette-list" role="listbox" aria-label="快速切换候选项">
        {items.length === 0 ? (
          <p className="command-palette-empty">没有匹配项，换个关键词试试。</p>
        ) : (
          items.map((item, idx) => {
            const showGroup = item.group !== currentGroup;
            currentGroup = item.group;
            return (
              <div key={item.id}>
                {showGroup && <div className="command-palette-group">{item.group}</div>}
                <button
                  type="button"
                  role="option"
                  aria-selected={idx === safeIndex}
                  className={`command-palette-item ${idx === safeIndex ? "active" : ""}`}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={item.onSelect}
                >
                  <span className="command-palette-icon" aria-hidden="true">{renderPaletteIcon(item.icon)}</span>
                  <span className="command-palette-text">
                    <strong>{item.title}</strong>
                    {item.subtitle && <small>{item.subtitle}</small>}
                  </span>
                </button>
              </div>
            );
          })
        )}
      </div>
      <footer className="command-palette-footer">
        <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
        <span><kbd>Enter</kbd> 打开</span>
        <span><kbd>Esc</kbd> 关闭</span>
      </footer>
    </Modal>
  );
}
