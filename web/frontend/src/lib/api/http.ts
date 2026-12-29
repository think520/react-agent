export interface ErrorEnvelope {
  error?: { code?: string; message?: string; details?: unknown };
}

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly code = "request_failed",
    public readonly status = 0,
    public readonly details?: unknown,
  ) {
    super(message);
  }
}

interface BobodanDesktopBridge {
  apiToken?: string;
  getApiToken?: () => string | null | undefined | Promise<string | null | undefined>;
}

// Per-bridge singleton cache so async Electron IPC (`getApiToken(): Promise<string>`)
// resolves once per bridge object instead of firing unawaited IPC invokes per request.
let cachedBridge: BobodanDesktopBridge | null = null;
let cachedDesktopToken: string | null = null;
let inflightTokenPromise: Promise<string> | null = null;

function currentDesktopBridge(): BobodanDesktopBridge | null {
  if (typeof window === "undefined") return null;
  const bridge = (window as Window & { bobodanDesktop?: BobodanDesktopBridge }).bobodanDesktop;
  return bridge ?? null;
}

function resetBridgeCacheIfChanged(bridge: BobodanDesktopBridge | null): void {
  if (bridge !== cachedBridge) {
    cachedBridge = bridge;
    cachedDesktopToken = null;
    inflightTokenPromise = null;
  }
}

/**
 * Synchronous accessor for the desktop Bearer token.
 * Supports direct `bridge.apiToken`, synchronous `bridge.getApiToken()`, and
 * returns the cached token once an async `bridge.getApiToken(): Promise<string>`
 * has resolved (triggering at most one background resolution if not started yet).
 */
export function getApiToken(): string {
  const bridge = currentDesktopBridge();
  resetBridgeCacheIfChanged(bridge);
  if (!bridge) return "";
  if (typeof bridge.apiToken === "string" && bridge.apiToken.trim()) {
    return bridge.apiToken.trim();
  }
  if (cachedDesktopToken !== null) {
    return cachedDesktopToken;
  }
  if (typeof bridge.getApiToken === "function") {
    if (inflightTokenPromise) {
      return "";
    }
    try {
      const raw = bridge.getApiToken();
      if (typeof raw === "string") {
        cachedDesktopToken = raw.trim();
        return cachedDesktopToken;
      }
      if (raw && typeof (raw as PromiseLike<unknown>).then === "function") {
        inflightTokenPromise = Promise.resolve(raw)
          .then((resolved) => {
            const token = typeof resolved === "string" ? resolved.trim() : "";
            if (cachedBridge === bridge) {
              cachedDesktopToken = token;
              inflightTokenPromise = null;
            }
            return token;
          })
          .catch(() => {
            if (cachedBridge === bridge) {
              cachedDesktopToken = "";
              inflightTokenPromise = null;
            }
            return "";
          });
        return "";
      }
      cachedDesktopToken = "";
    } catch {
      cachedDesktopToken = "";
    }
  }
  return "";
}

/**
 * Async resolver for the desktop Bearer token. Fast-paths synchronously when
 * no desktop bridge exists, `apiToken` is present, or the IPC promise already resolved.
 */
export async function resolveApiToken(): Promise<string> {
  const syncToken = getApiToken();
  if (syncToken) return syncToken;
  if (inflightTokenPromise) {
    return inflightTokenPromise;
  }
  return cachedDesktopToken ?? "";
}

/**
 * Attach library scope and optional desktop Bearer token to API request headers.
 */
export function applyApiHeaders(
  path: string,
  initHeaders?: HeadersInit,
  libraryIdOverride?: string,
  tokenOverride?: string,
): Headers {
  const headers = new Headers(initHeaders);
  const libraryId = libraryIdOverride !== undefined ? libraryIdOverride : activeLibraryId;
  if (libraryId && path.startsWith("/api/") && !path.startsWith("/api/libraries")) {
    headers.set("X-Bobodan-Library-ID", libraryId);
  }
  const token = tokenOverride !== undefined ? tokenOverride : getApiToken();
  if (token && path.startsWith("/api/") && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  return headers;
}

/**
 * Async header builder that awaits one-time Electron `getApiToken(): Promise<string>`
 * resolution before attaching `Authorization: Bearer <token>`.
 */
export async function applyApiHeadersAsync(
  path: string,
  initHeaders?: HeadersInit,
  libraryIdOverride?: string,
): Promise<Headers> {
  const token = path.startsWith("/api/") ? await resolveApiToken() : "";
  return applyApiHeaders(path, initHeaders, libraryIdOverride, token);
}

/**
 * 请求基座：库作用域头、桌面 Bearer 鉴权、错误信封、JSON 便捷方法（2026-10-17 从 lib/api.ts 抽出）。
 */

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = await applyApiHeadersAsync(path, init?.headers);
  const response = await fetch(path, { ...init, headers });
  if (!response.ok) {
    let body: ErrorEnvelope = {};
    try {
      body = (await response.json()) as ErrorEnvelope;
    } catch {
      // The fallback below remains user-readable when a proxy or server returns HTML.
    }
    throw new ApiError(
      body.error?.message || `请求失败 (${response.status})`,
      body.error?.code,
      response.status,
      body.error?.details,
    );
  }
  return response.json() as Promise<T>;
}

let activeLibraryId = localStorage.getItem("bobodan:library:active") || "";

export function setActiveLibraryId(libraryId: string | null) {
  activeLibraryId = libraryId || "";
  if (activeLibraryId) localStorage.setItem("bobodan:library:active", activeLibraryId);
  else localStorage.removeItem("bobodan:library:active");
}

export const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});


/** 当前生效的资料库 id（传输层/文档 URL 需要读它，写入口仍只有 setActiveLibraryId）。 */
export function getActiveLibraryId(): string {
  return activeLibraryId;
}
