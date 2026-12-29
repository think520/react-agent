import { useCallback, useEffect, useReducer, useRef } from "react";

import { StreamBuffer } from "../lib/streamBuffer";
import { prefersReducedMotion } from "../lib/motion";
import type { ChatStreamEvent } from "../lib/api";
import type { ChatStreamEventKind } from "../lib/chatStreamEvents";
import {
  foldChatStream,
  initialChatStreamState,
  isStaleSeq,
  rememberSeq,
  streamEffects,
  type ChatFoldInput,
  type ChatStreamState,
  type ProcessBrandState,
} from "../lib/chatFold";
import { reconcileSessionSnapshot } from "../lib/chatStateLedger";
import type { ChatMessage, KnowledgeContext } from "../types";

export type { ProcessBrandState } from "../lib/chatFold";

export interface StreamEventHandlers {
  /** Called when the backend assigns/echoes the chat session id. */
  onRunStarted?: (chatSessionId: string) => void;
  /** Current session id used to tag practice_ready artifacts. */
  getSessionId?: () => string | undefined;
  /** Called when a knowledge_context artifact arrives. */
  onKnowledgeContext?: (context: KnowledgeContext) => void;
}

/**
 * W3 F3 保留的「明确忽略」机制。
 *
 * 2026-10-17：原来这里登记了 `practice` / `learning_update` —— 后端没有生产者、前端没有消费者，
 * 已从服务端适配器（`web/backend/events.py`）和前端 union（`lib/chatStreamEvents.ts`）一并删除。
 * 保留空表，是为了以后真出现「收到了但决定不处理」的事件时，仍有一个**必须写明理由**的位置
 * （`hooks/useChatStream.test.ts` 会为每个事件名逼问一次：改变了状态，还是被明确忽略？）。
 */
export const IGNORED_STREAM_EVENTS: Partial<Record<ChatStreamEventKind, string>> = {};

/**
 * 流式聊天界面状态的**适配层**（W3 F1 + Alma Batch 1 账本 + Wave C1 off-React 心跳）。
 */
export function useChatStream() {
  const [state, rawDispatch] = useReducer(foldChatStream, initialChatStreamState);
  // Wave C1: keep lastWireAt in a ref so high-frequency tokens never trigger per-event React re-renders.
  const lastWireAtRef = useRef(0);
  const bufferRef = useRef<StreamBuffer | null>(null);
  const stateRef = useRef<ChatStreamState>(state);
  const appliedSeqRef = useRef<Record<string, number>>({});
  const lastLiveWriteAtRef = useRef(0);
  const entryFenceRef = useRef(0);

  const dispatch = useCallback((input: ChatFoldInput) => {
    if (input.kind === "stream" || input.kind === "delta-flush") {
      lastLiveWriteAtRef.current = Date.now();
    }
    stateRef.current = foldChatStream(stateRef.current, input);
    rawDispatch(input);
  }, []);

  const ensureBuffer = useCallback(() => {
    if (!bufferRef.current) {
      bufferRef.current = new StreamBuffer(
        (chunk) => dispatch({ kind: "delta-flush", content: chunk }),
        { reducedMotion: prefersReducedMotion },
      );
    }
    return bufferRef.current;
  }, [dispatch]);

  const resetBuffer = useCallback(() => {
    bufferRef.current?.reset();
    bufferRef.current = null;
  }, []);

  const drainBuffer = useCallback(() => bufferRef.current?.drain(), []);

  useEffect(() => () => resetBuffer(), [resetBuffer]);

  const applyEvent = useCallback((streamEvent: ChatStreamEvent, handlers: StreamEventHandlers = {}) => {
    if (isStaleSeq(appliedSeqRef.current, streamEvent)) return;
    appliedSeqRef.current = rememberSeq(appliedSeqRef.current, streamEvent);
    lastWireAtRef.current = Date.now();

    const effects = streamEffects(streamEvent);
    if (effects.sessionId) handlers.onRunStarted?.(effects.sessionId);
    if (effects.knowledgeContext) handlers.onKnowledgeContext?.(effects.knowledgeContext);

    if (streamEvent.event === "run_started") resetBuffer();
    if (streamEvent.event === "run_completed") drainBuffer();
    if (streamEvent.event === "run_failed") {
      dispatch({ kind: "stream", event: streamEvent, sessionId: handlers.getSessionId?.() });
      throw new Error(streamEvent.data.error.message);
    }
    if (streamEvent.event === "message_delta" && streamEvent.data.call_role !== "narration") {
      ensureBuffer().push(streamEvent.data.content);
    }
    dispatch({ kind: "stream", event: streamEvent, sessionId: handlers.getSessionId?.() });
  }, [dispatch, drainBuffer, ensureBuffer, resetBuffer]);

  const handleStreamEvent = applyEvent;

  const settleLastMessage = useCallback((failed = false, stopped = false) => {
    drainBuffer();
    dispatch({ kind: "settle", failed, stopped });
  }, [dispatch, drainBuffer]);

  const setMessages = useCallback((next: ChatMessage[] | ((current: ChatMessage[]) => ChatMessage[])) => {
    const messages = typeof next === "function" ? next(stateRef.current.messages) : next;
    lastLiveWriteAtRef.current = Date.now();
    dispatch({ kind: "replace-messages", messages });
  }, [dispatch]);

  const reconcileSnapshot = useCallback((
    snapshot: ChatMessage[],
    requestedAt: number,
    sending = false,
    entryFence?: number,
  ) => {
    const merged = reconcileSessionSnapshot(stateRef.current.messages, snapshot, {
      requestedAt,
      lastLiveWriteAt: lastLiveWriteAtRef.current,
      sending,
      entryFence,
      currentFence: entryFenceRef.current,
    });
    if (merged !== stateRef.current.messages) {
      dispatch({ kind: "replace-messages", messages: merged });
    }
  }, [dispatch]);

  const bumpEntryFence = useCallback(() => {
    entryFenceRef.current += 1;
    resetBuffer();
    appliedSeqRef.current = {};
    dispatch({ kind: "set-status", status: "" });
    dispatch({ kind: "set-brand", brandState: "ready" });
    dispatch({ kind: "clear-truncated" });
    return entryFenceRef.current;
  }, [dispatch, resetBuffer]);

  const getEntryFence = useCallback(() => entryFenceRef.current, []);

  const markWireActivity = useCallback(() => {
    const now = Date.now();
    lastLiveWriteAtRef.current = now;
    lastWireAtRef.current = now;
  }, []);

  const getLastWireAt = useCallback(() => lastWireAtRef.current, []);

  const setStatus = useCallback((status: string) => dispatch({ kind: "set-status", status }), [dispatch]);
  const setBrandState = useCallback(
    (brandState: ProcessBrandState) => dispatch({ kind: "set-brand", brandState }),
    [dispatch],
  );
  const clearTruncated = useCallback(() => dispatch({ kind: "clear-truncated" }), [dispatch]);

  return {
    messages: state.messages,
    setMessages,
    reconcileSnapshot,
    bumpEntryFence,
    getEntryFence,
    getLastWireAt,
    markWireActivity,
    status: state.status,
    setStatus,
    brandState: state.brandState,
    setBrandState,
    handleStreamEvent,
    applyEvent,
    settleLastMessage,
    truncated: state.truncated,
    clearTruncated,
  };
}