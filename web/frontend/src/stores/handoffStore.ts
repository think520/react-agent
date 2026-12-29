import { create } from "zustand";
import { persist } from "zustand/middleware";

/**
 * One-shot cross-page hand-offs (chat → practice, library → chat).
 *
 * Replaces the previous localStorage message bus (`bobodan:practice-topic`,
 * `bobodan:practice-web-research`, `bobodan:wiki-scope`, `bobodan:draft:new`
 * as a cross-page channel). Values persist across refreshes and are cleared
 * by the consuming page ("consume" semantics).
 */

interface HandoffState {
  practiceTopic: string | null;
  practiceWebResearchId: string | null;
  chatDraft: string | null;
  setPracticeTopic: (topic: string) => void;
  setPracticeWebResearch: (researchId: string | null) => void;
  clearPracticeHandoff: () => void;
  setChatDraft: (draft: string) => void;
  consumeChatDraft: () => string | null;
  reset: () => void;
}

function readLegacy<T>(key: string, parse: (raw: string) => T): T | null {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return null;
    localStorage.removeItem(key);
    return parse(raw);
  } catch {
    return null;
  }
}

export const useHandoffStore = create<HandoffState>()(
  persist(
    (set, get) => ({
      practiceTopic: readLegacy("bobodan:practice-topic", (raw) => raw),
      practiceWebResearchId: readLegacy("bobodan:practice-web-research", (raw) => raw),
      chatDraft: null,
      setPracticeTopic: (topic) => set({ practiceTopic: topic }),
      setPracticeWebResearch: (researchId) => set({ practiceWebResearchId: researchId }),
      clearPracticeHandoff: () => set({ practiceTopic: null, practiceWebResearchId: null }),
      setChatDraft: (draft) => set({ chatDraft: draft }),
      consumeChatDraft: () => {
        const draft = get().chatDraft;
        if (draft !== null) set({ chatDraft: null });
        return draft;
      },
      reset: () => set({ practiceTopic: null, practiceWebResearchId: null, chatDraft: null }),
    }),
    {
      name: "bobodan:handoff",
      partialize: (state) => ({
        practiceTopic: state.practiceTopic,
        practiceWebResearchId: state.practiceWebResearchId,
        chatDraft: state.chatDraft,
      }),
    },
  ),
);
