import { create } from "zustand";

export type NoticeTone = "error" | "info" | "success";

export interface AppNotice {
  id: string;
  message: string;
  code?: string;
  tone: NoticeTone;
}

interface NoticeState {
  notices: AppNotice[];
  pushNotice: (notice: { message: string; code?: string; tone?: NoticeTone }) => void;
  dismissNotice: (id: string) => void;
  clearNotices: () => void;
}

/** Keeps the surface readable: newest last, oldest dropped past the cap. */
export const MAX_NOTICES = 3;
export const AUTO_DISMISS_MS = 5000;

let noticeSeq = 0;
const dismissTimers = new Map<string, ReturnType<typeof setTimeout>>();

function clearTimer(id: string) {
  const timer = dismissTimers.get(id);
  if (timer !== undefined) {
    clearTimeout(timer);
    dismissTimers.delete(id);
  }
}

function armTimer(id: string, tone: NoticeTone, dismiss: (id: string) => void) {
  clearTimer(id);
  if (tone === "error") return;
  dismissTimers.set(
    id,
    setTimeout(() => {
      dismissTimers.delete(id);
      dismiss(id);
    }, AUTO_DISMISS_MS),
  );
}

/**
 * App-level notice surface (E1). Operation failures are triggered from cards,
 * dialogs and side panels whose local error text is easy to miss, so they are
 * reported here and rendered above every page by NoticeCenter.
 *
 * Ephemeral UI state only: nothing here is persisted and no business state is
 * duplicated (the server remains the source of truth for outcomes).
 */
export const useNoticeStore = create<NoticeState>()((set, get) => ({
  notices: [],
  pushNotice: ({ message, code, tone = "error" }) => {
    const text = message.trim();
    if (!text) return;
    let createdId = "";
    set((state) => {
      // An identical message is already on screen; do not stack duplicates.
      if (state.notices.some((notice) => notice.message === text)) return state;
      createdId = `notice-${++noticeSeq}`;
      const next = [...state.notices, { id: createdId, message: text, code, tone }];
      const dropped = next.slice(0, Math.max(0, next.length - MAX_NOTICES));
      dropped.forEach((item) => clearTimer(item.id));
      return { notices: next.slice(-MAX_NOTICES) };
    });
    if (createdId) {
      armTimer(createdId, tone, (id) => get().dismissNotice(id));
    }
  },
  dismissNotice: (id) => {
    clearTimer(id);
    set((state) => ({ notices: state.notices.filter((notice) => notice.id !== id) }));
  },
  clearNotices: () => {
    for (const id of Array.from(dismissTimers.keys())) clearTimer(id);
    set({ notices: [] });
  },
}));

export function pauseNoticeTimer(id: string) {
  clearTimer(id);
}

export function resumeNoticeTimer(id: string, tone: NoticeTone) {
  if (tone === "error") return;
  const store = useNoticeStore.getState();
  if (!store.notices.some((item) => item.id === id)) return;
  armTimer(id, tone, (targetId) => useNoticeStore.getState().dismissNotice(targetId));
}

/** Imperative helper for event handlers (outside the React render path). */
export function notifyError(message: string, code?: string) {
  useNoticeStore.getState().pushNotice({ message, code, tone: "error" });
}

/** Non-failure notice, e.g. an explained degradation (E3). */
export function notifyInfo(message: string) {
  useNoticeStore.getState().pushNotice({ message, tone: "info" });
}
