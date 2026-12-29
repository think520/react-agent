import { useEffect } from "react";

import type { ReviewQueue } from "../types";

export interface BobodanDesktopBridge {
  notifyReviewReminder?: (payload: { dueCount: number; title: string; body: string }) => void | Promise<void>;
}

const CHECK_INTERVAL_MS = 60 * 60 * 1000; // 1 hour

function localDateKey(date = new Date()): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function getDueReviewCount(review: ReviewQueue | null | undefined): number {
  if (!review) return 0;
  if (Array.isArray(review.due_concepts)) return review.due_concepts.length;
  const fallback = (review as { queue?: unknown[] }).queue;
  if (Array.isArray(fallback)) return fallback.length;
  return 0;
}

export function shouldSendReviewReminder(
  dueCount: number,
  lastSentDay: string | null,
  today = localDateKey(),
): boolean {
  return dueCount > 0 && lastSentDay !== today;
}

export function sendDesktopReviewReminder(dueCount: number, libraryName?: string): boolean {
  if (dueCount <= 0 || typeof window === "undefined") return false;
  const title = libraryName ? `「${libraryName}」有 ${dueCount} 项待复习` : `今日有 ${dueCount} 项待复习`;
  const body = "趁记忆清晰花几分钟巩固一下，保持学习节奏。";
  const bridge = (window as { bobodanDesktop?: BobodanDesktopBridge }).bobodanDesktop?.notifyReviewReminder;
  if (typeof bridge === "function") {
    void bridge({ dueCount, title, body });
    return true;
  }
  if (typeof Notification !== "undefined" && Notification.permission === "granted") {
    try {
      new Notification(title, { body });
      return true;
    } catch {
      return false;
    }
  }
  return false;
}

/**
 * Periodically checks due review items and triggers a once-per-day desktop
 * reminder via Electron bridge (`window.bobodanDesktop.notifyReviewReminder`)
 * or permitted browser Notification fallback.
 */
export function useReviewReminder({
  review,
  libraryId,
  libraryName,
  enabled = true,
}: {
  review: ReviewQueue | null;
  libraryId?: string | null;
  libraryName?: string;
  enabled?: boolean;
}) {
  const dueCount = getDueReviewCount(review);

  useEffect(() => {
    if (!enabled || dueCount <= 0) return;
    const storageKey = `bobodan:review-reminder:${libraryId || "default"}`;

    const maybeNotify = () => {
      const today = localDateKey();
      let lastSent: string | null;
      try {
        lastSent = localStorage.getItem(storageKey);
      } catch {
        return;
      }
      if (!shouldSendReviewReminder(dueCount, lastSent, today)) return;
      if (sendDesktopReviewReminder(dueCount, libraryName)) {
        try {
          localStorage.setItem(storageKey, today);
        } catch {
          // ignore storage quota errors
        }
      }
    };

    maybeNotify();
    const timer = window.setInterval(maybeNotify, CHECK_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [dueCount, enabled, libraryId, libraryName]);
}
