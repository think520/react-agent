import { create } from "zustand";
import { persist } from "zustand/middleware";

import type { Attribution, KnowledgeContext, PersonalKnowledgeItem } from "../types";

export type WorkspaceTab = "files" | "notes" | "evidence";

export type WorkspacePreview =
  | {
      kind: "document";
      documentId: string;
      title: string;
      chunkId?: string | null;
      collection?: "material" | "wiki";
      heading?: string | null;
      page?: number | null;
      slide?: number | null;
    }
  | {
      kind: "note";
      noteId: string;
      note?: PersonalKnowledgeItem | null;
    }
  | {
      kind: "concept";
      conceptId: string;
    };

export interface LearningProfile {
  displayName?: string;
  learningGoal?: string;
  memoryEnabled?: boolean;
  webEnabled?: boolean;
}

/** Mirrors LibrarySetupOptions in AppShell (kept structural to avoid a component import). */
export interface LibrarySetupDialogState {
  initialMode?: "create" | "open" | "migrate";
  importCount?: number;
}

interface UiState {
  // Persisted preferences (previously scattered localStorage keys).
  leftSidebarOpen: boolean;
  rightSidebarOpen: boolean;
  documentScope: string[];
  strictDocumentScope: boolean;
  newSessionProvider: string;
  learningProfile: LearningProfile;
  workspacePreviewWidth: number;
  // Ephemeral UI state (mobile overlays / hover previews / dialogs / context panel).
  mobileSidebarOpen: boolean;
  mobileContextOpen: boolean;
  leftPreview: boolean;
  rightPreview: boolean;
  onboardingOpen: boolean;
  librarySetup: LibrarySetupDialogState | null;
  conceptDetailId: string | null;
  graphRevision: number;
  notesRevision: number;
  knowledgeContext: KnowledgeContext | null;
  sourceContext: Attribution | null;
  workspaceTab: WorkspaceTab;
  workspacePreview: WorkspacePreview | null;
  workspaceListCollapsed: boolean;
  lastChatSessionId: string | null;
  lastChatSessionTitle: string;
  setPanelOpen: (side: "left" | "right", open: boolean) => void;
  setMobileSidebarOpen: (open: boolean) => void;
  setMobileContextOpen: (open: boolean) => void;
  setPreview: (side: "left" | "right", open: boolean) => void;
  togglePreview: (side: "left" | "right") => void;
  setOnboardingOpen: (open: boolean) => void;
  openLibrarySetup: (options?: LibrarySetupDialogState) => void;
  closeLibrarySetup: () => void;
  setConceptDetailId: (conceptId: string | null) => void;
  bumpGraphRevision: () => void;
  bumpNotesRevision: () => void;
  setKnowledgeContext: (context: KnowledgeContext | null) => void;
  setSourceContext: (attribution: Attribution | null) => void;
  setWorkspaceTab: (tab: WorkspaceTab) => void;
  setWorkspacePreview: (preview: WorkspacePreview | null) => void;
  setWorkspaceListCollapsed: (collapsed: boolean) => void;
  setWorkspacePreviewWidth: (width: number) => void;
  setLastChatSession: (sessionId: string | null, title?: string) => void;
  setDocumentScope: (documentIds: string[]) => void;
  toggleDocumentScope: (documentId: string) => void;
  pruneDocumentScope: (validIds: string[]) => void;
  clearDocumentScope: () => void;
  setStrictDocumentScope: (strict: boolean) => void;
  toggleStrictDocumentScope: () => void;
  setNewSessionProvider: (provider: string) => void;
  setLearningProfile: (profile: LearningProfile) => void;
}

function readLegacyJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}

function readLegacyPreviewWidth(): number {
  try {
    const saved = Number(localStorage.getItem("bobodan:chat-split-width"));
    return Number.isFinite(saved) && saved >= 360 && saved <= 560 ? saved : 440;
  } catch {
    return 440;
  }
}

export const useUiStore = create<UiState>()(
  persist(
    (set) => ({
      // Legacy keys are only used as initial defaults for users migrating from
      // the pre-store version; the persisted "bobodan:ui" entry wins afterwards.
      leftSidebarOpen: localStorage.getItem("bobodan:sidebar:left") !== "false",
      rightSidebarOpen: localStorage.getItem("bobodan:sidebar:right") !== "false",
      documentScope: readLegacyJson<string[]>("bobodan:scope:documents", []),
      strictDocumentScope: localStorage.getItem("bobodan:scope:strict") === "true",
      newSessionProvider: localStorage.getItem("bobodan:provider:new") || "",
      learningProfile: readLegacyJson<LearningProfile>("bobodan:learning-profile", {}),
      workspacePreviewWidth: readLegacyPreviewWidth(),
      mobileSidebarOpen: false,
      mobileContextOpen: false,
      leftPreview: false,
      rightPreview: false,
      onboardingOpen: false,
      librarySetup: null,
      conceptDetailId: null,
      graphRevision: 0,
      notesRevision: 0,
      knowledgeContext: null,
      sourceContext: null,
      workspaceTab: "files",
      workspacePreview: null,
      workspaceListCollapsed: false,
      lastChatSessionId: null,
      lastChatSessionTitle: "",
      setPanelOpen: (side, open) => set(side === "left" ? { leftSidebarOpen: open } : { rightSidebarOpen: open }),
      setMobileSidebarOpen: (open) => set({ mobileSidebarOpen: open }),
      setMobileContextOpen: (open) => set({ mobileContextOpen: open }),
      setPreview: (side, open) => set(side === "left" ? { leftPreview: open } : { rightPreview: open }),
      togglePreview: (side) => set((state) => side === "left"
        ? { leftPreview: !state.leftPreview }
        : { rightPreview: !state.rightPreview }),
      setOnboardingOpen: (open) => set({ onboardingOpen: open }),
      openLibrarySetup: (options = {}) => set({ librarySetup: options }),
      closeLibrarySetup: () => set({ librarySetup: null }),
      setConceptDetailId: (conceptId) => set({ conceptDetailId: conceptId }),
      bumpGraphRevision: () => set((state) => ({ graphRevision: state.graphRevision + 1 })),
      bumpNotesRevision: () => set((state) => ({ notesRevision: state.notesRevision + 1 })),
      setKnowledgeContext: (context) => set({ knowledgeContext: context }),
      setSourceContext: (attribution) => set({ sourceContext: attribution }),
      setWorkspaceTab: (tab) => set({ workspaceTab: tab }),
      setWorkspacePreview: (preview) => set({ workspacePreview: preview }),
      setWorkspaceListCollapsed: (collapsed) => set({ workspaceListCollapsed: collapsed }),
      setWorkspacePreviewWidth: (width) => set({ workspacePreviewWidth: Math.max(360, Math.min(560, Math.round(width))) }),
      setLastChatSession: (sessionId, title = "") => set({ lastChatSessionId: sessionId, lastChatSessionTitle: sessionId ? title : "" }),
      setDocumentScope: (documentIds) => set({ documentScope: Array.from(new Set(documentIds)) }),
      toggleDocumentScope: (documentId) => set((state) => ({
        documentScope: state.documentScope.includes(documentId)
          ? state.documentScope.filter((id) => id !== documentId)
          : [...state.documentScope, documentId],
      })),
      pruneDocumentScope: (validIds) => set((state) => {
        const valid = new Set(validIds);
        const pruned = state.documentScope.filter((id) => valid.has(id));
        return pruned.length === state.documentScope.length ? {} : { documentScope: pruned };
      }),
      clearDocumentScope: () => set({ documentScope: [] }),
      setStrictDocumentScope: (strict) => set({ strictDocumentScope: strict }),
      toggleStrictDocumentScope: () => set((state) => ({ strictDocumentScope: !state.strictDocumentScope })),
      setNewSessionProvider: (provider) => set({ newSessionProvider: provider }),
      setLearningProfile: (profile) => set({ learningProfile: profile }),
    }),
    {
      name: "bobodan:ui",
      partialize: (state) => ({
        leftSidebarOpen: state.leftSidebarOpen,
        rightSidebarOpen: state.rightSidebarOpen,
        documentScope: state.documentScope,
        strictDocumentScope: state.strictDocumentScope,
        newSessionProvider: state.newSessionProvider,
        learningProfile: state.learningProfile,
        workspacePreviewWidth: state.workspacePreviewWidth,
      }),
    },
  ),
);
