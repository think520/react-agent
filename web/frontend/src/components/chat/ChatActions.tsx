import { ArrowUpRight, BookmarkPlus, BookOpen, Check, Copy, RotateCcw } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import type { FollowUpSuggestion } from "../../lib/chatFollowUps";

/** Chat 的 Actions 层（W-F7）：回答下方的可执行动作（练习 / 记到笔记 / 复制 / 快捷追问）。 */
export function AnswerActions({
  content = "",
  onPreparePractice,
  onSaveNote,
  followUps,
  disabled = false,
  onFollowUp,
}: {
  content?: string;
  onPreparePractice: () => void;
  onSaveNote?: () => void;
  followUps?: FollowUpSuggestion[];
  disabled?: boolean;
  onFollowUp?: (prompt: string) => void;
}) {
  const [copied, setCopied] = useState(false);
  const [savedNote, setSavedNote] = useState(false);
  const timerRef = useRef<number | null>(null);
  const noteTimerRef = useRef<number | null>(null);

  useEffect(() => () => {
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    if (noteTimerRef.current !== null) window.clearTimeout(noteTimerRef.current);
  }, []);

  async function handleCopy() {
    if (!content) return;
    try {
      await navigator.clipboard?.writeText(content);
      setCopied(true);
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  }

  function handleSaveNote() {
    if (!onSaveNote) return;
    onSaveNote();
    setSavedNote(true);
    if (noteTimerRef.current !== null) window.clearTimeout(noteTimerRef.current);
    noteTimerRef.current = window.setTimeout(() => setSavedNote(false), 1800);
  }

  return (
    <div className="answer-footer-block">
      <div className="answer-actions">
        <button className="quiet-button" type="button" onClick={onPreparePractice}>
          <BookOpen size={16} />
          生成 5 道练习
        </button>
        {content && onSaveNote && (
          <button
            className={`quiet-button haptic-settle${savedNote ? " mc-copy-sweep" : ""}`}
            type="button"
            disabled={disabled}
            aria-label={savedNote ? "已记到笔记" : "记到笔记"}
            onClick={handleSaveNote}
          >
            <span className="action-icon-slot" data-active={savedNote ? "alt" : "base"}>
              <BookmarkPlus size={16} className="action-icon-base" />
              <Check size={16} className="action-icon-alt" />
            </span>
            {savedNote ? "已记到笔记" : "记到笔记"}
          </button>
        )}
        {content && (
          <button
            className={`quiet-button haptic-settle${copied ? " mc-copy-sweep" : ""}`}
            type="button"
            aria-label={copied ? "已复制回答" : "复制回答"}
            onClick={() => void handleCopy()}
          >
            <span className="action-icon-slot" data-active={copied ? "alt" : "base"}>
              <Copy size={16} className="action-icon-base" />
              <Check size={16} className="action-icon-alt" />
            </span>
            {copied ? "已复制" : "复制"}
          </button>
        )}
      </div>
      {followUps && followUps.length > 0 && onFollowUp && (
        <div className="answer-followups" aria-label="继续追问">
          {followUps.map((item) => (
            <button
              key={item.label}
              type="button"
              className="followup-chip"
              disabled={disabled}
              onClick={() => onFollowUp(item.prompt)}
            >
              <span>{item.label}</span>
              <ArrowUpRight size={16} aria-hidden="true" />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function AnswerFailure({ message, disabled, onRetry }: { message: string; disabled: boolean; onRetry: () => void }) {
  return <div className="answer-failure"><span>{message}</span><button className="quiet-button" disabled={disabled} onClick={onRetry}><RotateCcw size={16} />重新发送本轮</button></div>;
}
