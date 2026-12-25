/**
 * Parsing for @mention triggers in the chat composer.
 */

const MENTION_PATTERN = /(?:^|\s)@([^\s@]*)$/;

export type MentionTab = "document" | "note" | "mistake" | "session";

export const MENTION_TABS: readonly MentionTab[] = ["document", "note", "mistake", "session"];

export interface MentionMatch {
  /** The raw text after "@" (may be empty while the palette is open). */
  raw: string;
  /** Lowercased filter query; empty when a tab keyword ("资料"/"笔记"/"错题"/"会话") is typed. */
  query: string;
  /** Tab forced by typing the keyword after "@", if any. */
  forcedTab: MentionTab | null;
}

const KEYWORD_TABS: Record<string, MentionTab> = {
  "资料": "document",
  "笔记": "note",
  "错题": "mistake",
  "会话": "session",
};

export function parseMentionDraft(draft: string): MentionMatch | null {
  if (draft.startsWith("/")) return null;
  const match = draft.match(MENTION_PATTERN);
  if (!match) return null;
  const raw = match[1];
  const forcedTab = KEYWORD_TABS[raw] ?? null;
  return { raw, query: forcedTab ? "" : raw.toLocaleLowerCase(), forcedTab };
}
