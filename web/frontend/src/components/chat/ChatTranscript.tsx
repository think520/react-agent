import { BookmarkPlus, BookOpen, Copy, MessageSquareText, Sparkles } from "lucide-react";
import { memo, useMemo, useRef } from "react";

import type { ProcessBrandState } from "../../hooks/useChatStream";
import { useStableCallback as useStable } from "../../hooks/useStableCallback";
import { useTextSelection } from "../../hooks/useTextSelection";
import { BobodanProcess } from "../../pages/chat/chatPrimitives";
import { notifyInfo } from "../../stores/noticeStore";
import type { Attribution, ChatArtifact, ChatMessage, SourceRef } from "../../types";
import { SelectionActionBar, type SelectionToolbarAction } from "../SelectionActionBar";
import { rowKeyOf } from "../../lib/chatStateLedger";
import { AssistantMessage, UserMessage } from "./ChatMessage";

type Reference = NonNullable<ChatMessage["references"]>[number];

type AssistantProps = Parameters<typeof AssistantMessage>[0];

function hasInteractiveArtifact(message: ChatMessage): boolean {
  return Boolean(message.artifacts?.some((artifact) => artifact.type !== "run_summary"));
}

const MemoUserMessage = memo(UserMessage);
// Wave C1: run_summary 由 AssistantMessage 内部直接渲染、不走 renderArtifact；
// 仅含 run_summary 的历史消息忽略 renderArtifact 与全局 sending 变化，杜绝流式期间全量历史重渲染。
const MemoAssistantMessage = memo(AssistantMessage, (prev: AssistantProps, next: AssistantProps) => {
  const interactive = hasInteractiveArtifact(next.message);
  const needsSending = Boolean(next.isLatest || interactive || next.message.failed || next.message.stopped || next.message.pending);
  for (const key of Object.keys(next) as (keyof AssistantProps)[]) {
    if (key === "renderArtifact" && !interactive) continue;
    if (key === "sending" && !needsSending) continue;
    if (!Object.is(prev[key], next[key])) return false;
  }
  return true;
});

/** Chat 的 Transcript 层（W-F7）：消息列表 + 截断提示 + 回答划词操作 + 收尾状态。 */
export function ChatTranscript({
  messages,
  status,
  brandState,
  assistantName,
  sending,
  streamSlow,
  onCheckStreamStatus,
  onStopStream,
  error,
  truncated,
  onContinue,
  onPreparePractice,
  onSaveNote,
  onFollowUp,
  onSelectionExplain,
  onSelectionQuote,
  onSelectionPractice,
  onSelectionSaveNote,
  onRetry,
  renderArtifact,
  onOpenReference,
  onOpenSources,
  onOpenCitation,
}: {
  messages: ChatMessage[];
  status: string | null;
  brandState: ProcessBrandState;
  assistantName: string;
  sending: boolean;
  streamSlow?: boolean;
  onCheckStreamStatus?: () => void;
  onStopStream?: () => void;
  error: string;
  truncated: { continuing: boolean } | null;
  onContinue: () => void;
  onPreparePractice: (index: number) => void;
  onSaveNote?: (index: number) => void;
  onFollowUp?: (prompt: string) => void;
  onSelectionExplain?: (quote: string) => void;
  onSelectionQuote?: (quote: string) => void;
  onSelectionPractice?: (quote: string) => void;
  onSelectionSaveNote?: (quote: string) => void;
  onRetry: (index: number, retryFailed?: boolean) => void;
  renderArtifact: (artifact: ChatArtifact) => React.ReactNode;
  onOpenReference: (reference: Reference) => void;
  onOpenSources: (attribution: Attribution) => void;
  onOpenCitation?: (source: SourceRef) => void;
}) {
  const preparePractice = useStable(onPreparePractice);
  const saveNoteStable = useStable((index: number) => {
    onSaveNote?.(index);
  });
  const followUpStable = useStable((prompt: string) => {
    onFollowUp?.(prompt);
  });
  const retry = useStable(onRetry);
  const openReference = useStable(onOpenReference);
  const openSources = useStable(onOpenSources);
  const openCitationStable = useStable((source: SourceRef) => {
    onOpenCitation?.(source);
  });
  const containerRef = useRef<HTMLDivElement>(null);
  const hasSelectionHandlers = Boolean(
    onSelectionExplain || onSelectionQuote || onSelectionPractice || onSelectionSaveNote,
  );
  const { selection, clearSelection, captureNow } = useTextSelection(containerRef, {
    enabled: !sending && hasSelectionHandlers,
    matchSelector: '[data-selectable-answer="true"]',
  });

  const selectionActions = useMemo<SelectionToolbarAction[]>(() => {
    const quote = selection.quote;
    if (!quote) return [];
    const actions: SelectionToolbarAction[] = [];
    if (onSelectionExplain) {
      actions.push({
        id: "explain",
        label: "解释这段",
        icon: <Sparkles size={13} />,
        primary: true,
        onClick: () => {
          onSelectionExplain(quote);
          clearSelection();
        },
      });
    }
    if (onSelectionQuote) {
      actions.push({
        id: "quote",
        label: "引用追问",
        icon: <MessageSquareText size={13} />,
        onClick: () => {
          onSelectionQuote(quote);
          clearSelection();
        },
      });
    }
    if (onSelectionPractice) {
      actions.push({
        id: "practice",
        label: "基于此出题",
        icon: <BookOpen size={13} />,
        onClick: () => {
          onSelectionPractice(quote);
          clearSelection();
        },
      });
    }
    if (onSelectionSaveNote) {
      actions.push({
        id: "save-note",
        label: "记到笔记",
        icon: <BookmarkPlus size={13} />,
        onClick: () => {
          onSelectionSaveNote(quote);
          clearSelection();
        },
      });
    }
    actions.push({
      id: "copy",
      label: "复制",
      icon: <Copy size={13} />,
      onClick: () => {
        void navigator.clipboard?.writeText(quote).then(() => notifyInfo("已复制选中内容")).catch(() => undefined);
        clearSelection();
      },
    });
    return actions;
  }, [clearSelection, onSelectionExplain, onSelectionPractice, onSelectionQuote, onSelectionSaveNote, selection.quote]);

  const lastIndex = messages.length - 1;
  const stableFollowUpProp = onFollowUp ? followUpStable : undefined;
  const stableSaveNoteProp = onSaveNote ? saveNoteStable : undefined;
  const stableOpenCitationProp = onOpenCitation ? openCitationStable : undefined;

  return (
    <div className="conversation" ref={containerRef} onMouseUp={captureNow}>
      {messages.map((message, index) => {
        const isLast = index === lastIndex;
        const rowKey = rowKeyOf(message, index);
        return message.role === "user"
          ? <MemoUserMessage key={rowKey} message={message} onOpenReference={openReference} />
          : <MemoAssistantMessage
              key={rowKey}
              message={message}
              index={index}
              isLatest={isLast}
              assistantName={assistantName}
              // 过程状态只属于正在生成的那一条；给历史消息传固定值，memo 才不会被流式状态打穿。
              status={isLast ? status : null}
              brandState={isLast ? brandState : "ready"}
              sending={sending}
              error={isLast || message.failed ? error : ""}
              onPreparePractice={preparePractice}
              onSaveNote={stableSaveNoteProp}
              onFollowUp={stableFollowUpProp}
              onRetry={retry}
              renderArtifact={renderArtifact}
              onOpenSources={openSources}
              onOpenCitation={stableOpenCitationProp}
            />;
      })}
      {sending && streamSlow && (
        <div className="stream-slow-banner" role="status">
          <span>模型已超过 25 秒未返回新内容，仍在等待响应…</span>
          <div className="stream-slow-actions">
            {onCheckStreamStatus && (
              <button type="button" className="quiet-button" onClick={onCheckStreamStatus}>同步状态</button>
            )}
            {onStopStream && (
              <button type="button" className="quiet-button" onClick={onStopStream}>停止生成</button>
            )}
          </div>
        </div>
      )}
      {truncated && !truncated.continuing && (
        <div className="answer-truncated" role="status">
          <span>这次回答被输出长度上限截断了，没有写完。</span>
          <button className="quiet-button" disabled={sending} onClick={onContinue}>接着写</button>
        </div>
      )}
      {status && !messages.at(-1)?.pending && <BobodanProcess state={brandState} detail={status} />}
      {selection.quote && selectionActions.length > 0 && (
        <SelectionActionBar
          quote={selection.quote}
          anchor={selection.anchor}
          actions={selectionActions}
          onClose={clearSelection}
        />
      )}
    </div>
  );
}
