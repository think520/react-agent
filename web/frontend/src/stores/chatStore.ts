/**
 * Chat 页的 UI 状态（2026-10-17 M2 store-lift 第 1 步）。
 *
 * 借鉴 openhanako 的 store 约定：状态在 zustand，读写由模块级 setter 完成 ——
 * 组件只订阅需要的字段；将来的 `chatActions` 直接用 `useChatUiStore.getState()/setState()`，
 * 不再需要往 hook 里传 30 多个依赖（这正是 M2 两次拆分失败的根因）。
 */
import { create } from "zustand";

import type { MentionTab } from "../lib/mention";
import type { ChatAttachment, ChatReference } from "../types";

const emptySelections: Record<string, string[]> = {};
const emptyFlags: Record<string, boolean> = {};

export interface ChatUiState {
  sending: boolean;
  /** Keyed by `${libraryId}:${sessionId}` for background/parallel streams. */
  streamingSessionKeys: Record<string, boolean>;
  /** Sessions whose background run completed while the user was viewing elsewhere. */
  unreadSessionIds: Record<string, boolean>;
  hasUnsentDraft: boolean;
  stopActiveRun: (() => void) | null;
  practiceStarting: string;
  inlineError: string;
  paletteIndex: number;
  paletteDismissed: boolean;
  references: ChatReference[];
  attachments: ChatAttachment[];
  webOnce: boolean;
  webSelections: Record<string, string[]>;
  mentionTab: MentionTab;
  mentionIndex: number;
  mentionDismissed: boolean;
}

const initialState: ChatUiState = {
  sending: false,
  streamingSessionKeys: emptyFlags,
  unreadSessionIds: emptyFlags,
  hasUnsentDraft: false,
  stopActiveRun: null,
  practiceStarting: "",
  inlineError: "",
  paletteIndex: 0,
  paletteDismissed: false,
  references: [],
  attachments: [],
  webOnce: false,
  webSelections: emptySelections,
  mentionTab: "document",
  mentionIndex: 0,
  mentionDismissed: false,
};

export const useChatUiStore = create<ChatUiState>(() => ({ ...initialState }));

/** 重置（会话切换 / 测试用）：只重置 UI 字段，不清其他 store。 */
export function resetChatUiState() {
  useChatUiStore.setState({ ...initialState });
}

export function sessionStreamKey(libraryId: string | null | undefined, sessionId: string | null | undefined): string {
  return `${libraryId || "default"}:${sessionId || "new"}`;
}

export function markSessionStreaming(key: string, active: boolean) {
  useChatUiStore.setState((state) => {
    const next = { ...state.streamingSessionKeys };
    if (active) next[key] = true;
    else delete next[key];
    return { streamingSessionKeys: next };
  });
}

export function markSessionUnread(sessionId: string) {
  if (!sessionId) return;
  useChatUiStore.setState((state) => (
    state.unreadSessionIds[sessionId]
      ? state
      : { unreadSessionIds: { ...state.unreadSessionIds, [sessionId]: true } }
  ));
}

export function clearSessionUnread(sessionId: string | null | undefined) {
  if (!sessionId) return;
  useChatUiStore.setState((state) => {
    if (!state.unreadSessionIds[sessionId]) return state;
    const next = { ...state.unreadSessionIds };
    delete next[sessionId];
    return { unreadSessionIds: next };
  });
}

type Updater<T> = T | ((current: T) => T);

function apply<T>(value: Updater<T>, current: T): T {
  return typeof value === "function" ? (value as (current: T) => T)(current) : value;
}

export const setSending = (value: Updater<boolean>) => useChatUiStore.setState((state) => ({ sending: apply(value, state.sending) }));
export const setHasUnsentDraft = (value: Updater<boolean>) => useChatUiStore.setState((state) => ({ hasUnsentDraft: apply(value, state.hasUnsentDraft) }));
export const setStopActiveRun = (fn: (() => void) | null) => useChatUiStore.setState({ stopActiveRun: fn });
export const setPracticeStarting = (value: Updater<string>) => useChatUiStore.setState((state) => ({ practiceStarting: apply(value, state.practiceStarting) }));
export const setInlineError = (value: Updater<string>) => useChatUiStore.setState((state) => ({ inlineError: apply(value, state.inlineError) }));
export const setPaletteIndex = (value: Updater<number>) => useChatUiStore.setState((state) => ({ paletteIndex: apply(value, state.paletteIndex) }));
export const setPaletteDismissed = (value: Updater<boolean>) => useChatUiStore.setState((state) => ({ paletteDismissed: apply(value, state.paletteDismissed) }));
export const setReferences = (value: Updater<ChatReference[]>) => useChatUiStore.setState((state) => ({ references: apply(value, state.references) }));
export const setAttachments = (value: Updater<ChatAttachment[]>) => useChatUiStore.setState((state) => ({ attachments: apply(value, state.attachments) }));
export const setWebOnce = (value: Updater<boolean>) => useChatUiStore.setState((state) => ({ webOnce: apply(value, state.webOnce) }));
export const setWebSelections = (value: Updater<Record<string, string[]>>) => useChatUiStore.setState((state) => ({ webSelections: apply(value, state.webSelections) }));
export const setMentionTab = (value: Updater<MentionTab>) => useChatUiStore.setState((state) => ({ mentionTab: apply(value, state.mentionTab) }));
export const setMentionIndex = (value: Updater<number>) => useChatUiStore.setState((state) => ({ mentionIndex: apply(value, state.mentionIndex) }));
export const setMentionDismissed = (value: Updater<boolean>) => useChatUiStore.setState((state) => ({ mentionDismissed: apply(value, state.mentionDismissed) }));
