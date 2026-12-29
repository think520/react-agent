/**
 * Chat message state reconciliation ledger (adapted from Alma threadStateLedger / PM-011 / PM-155 / PM-364).
 *
 * Guarantees:
 * 1. Row keys follow stable send identity (`client_id || id`) instead of raw array indices.
 * 2. Stale server snapshots requested before the latest live write — or while a turn is actively
 *    streaming — can never silently erase in-flight or newly written local messages.
 * 3. When a persisted snapshot replaces optimistic rows, matching `client_id` keys are preserved
 *    so React preserves component instances, memo boundaries, and scroll anchors without flicker.
 */

import type { ChatMessage } from "../types";

let clientSeq = 0;

export function makeClientId(prefix = "msg"): string {
  clientSeq += 1;
  return `${prefix}-${Date.now().toString(36)}-${clientSeq.toString(36)}`;
}

export function rowKeyOf(message: ChatMessage, fallbackIndex: number): string {
  if (message.client_id) return message.client_id;
  if (message.id) return message.id;
  return `${message.role}-${fallbackIndex}`;
}

export interface ReconcileOptions {
  requestedAt: number;
  lastLiveWriteAt: number;
  sending: boolean;
  /** Optional session entry fence: stale snapshots from an older fence are dropped. */
  entryFence?: number;
  currentFence?: number;
}

/**
 * Reconcile an incoming server message snapshot against the current live message list.
 */
export function reconcileSessionSnapshot(
  current: ChatMessage[],
  snapshot: ChatMessage[],
  opts: ReconcileOptions,
): ChatMessage[] {
  const { requestedAt, lastLiveWriteAt, sending, entryFence, currentFence } = opts;

  if (
    typeof entryFence === "number"
    && typeof currentFence === "number"
    && entryFence !== currentFence
  ) {
    return current;
  }

  // Never let an older fetch overwrite live writes that occurred after the request began.
  const hasLivePending = current.some((msg) => msg.pending);
  if ((sending || hasLivePending) && snapshot.length < current.length) {
    return current;
  }
  if (requestedAt < lastLiveWriteAt && snapshot.length <= current.length && current.length > 0) {
    return current;
  }

  // Carry over stable `client_id` from matching local rows so optimistic rows don't remount.
  const merged = snapshot.map((incoming, idx) => {
    const prev = current[idx];
    if (
      prev
      && prev.client_id
      && !incoming.client_id
      && prev.role === incoming.role
      && (prev.content === incoming.content || prev.pending || incoming.content.startsWith(prev.content.slice(0, 24)))
    ) {
      return { ...incoming, client_id: prev.client_id };
    }
    return incoming;
  });

  // If current had a trailing pending/optimistic tail written during an active run, keep it.
  if (sending && hasLivePending && current.length > merged.length) {
    const tail = current.slice(merged.length);
    if (tail.some((msg) => msg.pending || msg.client_id)) {
      return [...merged, ...tail];
    }
  }

  return merged;
}
