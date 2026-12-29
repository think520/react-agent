const RECENT_SESSIONS_KEY = "bobodan:recent-sessions";
const MAX_RECENT_SESSIONS = 8;

export function recordRecentSession(sessionId: string): void {
  if (!sessionId) return;
  try {
    const raw = localStorage.getItem(RECENT_SESSIONS_KEY);
    const prev = raw ? (JSON.parse(raw) as string[]) : [];
    const next = [sessionId, ...prev.filter((id) => id !== sessionId)].slice(0, MAX_RECENT_SESSIONS);
    localStorage.setItem(RECENT_SESSIONS_KEY, JSON.stringify(next));
  } catch {
    // ignore storage errors
  }
}

export function readRecentSessions(): string[] {
  try {
    const raw = localStorage.getItem(RECENT_SESSIONS_KEY);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}
