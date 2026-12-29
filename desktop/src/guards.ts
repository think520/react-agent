/**
 * Pure security guards for the Electron desktop shell (zero Electron runtime deps).
 *
 * Enforces:
 * - Navigation confinement to the local sidecar origin (`http://127.0.0.1:<port>`)
 * - Strict Bearer token scoping (`http://127.0.0.1:<port>/api/*` ONLY)
 * - Executable local-file Reveal-only policy (never `shell.openPath` on scripts/binaries)
 */

import path from "node:path";

export const EXECUTABLE_EXTENSIONS: ReadonlySet<string> = new Set([
  ".exe",
  ".bat",
  ".cmd",
  ".ps1",
  ".vbs",
  ".msi",
  ".com",
  ".scr",
  ".js",
  ".jar",
  ".jse",
  ".wsf",
  ".wsh",
  ".hta",
  ".pif",
  ".lnk",
  ".reg",
  ".msc",
  ".cpl",
]);

/**
 * Returns true if `filePath` ends with an executable or script extension on Windows.
 * Strips trailing dots and whitespace because Windows NTFS ignores them during dispatch.
 */
export function isExecutablePath(filePath: string): boolean {
  const cleaned = String(filePath || "").trim().replace(/[.\s]+$/, "");
  if (!cleaned) return false;
  const ext = path.extname(cleaned).toLowerCase();
  return EXECUTABLE_EXTENSIONS.has(ext);
}

/**
 * Policy for local file open actions: executable/script files MUST be revealed
 * in Explorer (`shell.showItemInFolder`) and never executed via `shell.openPath`.
 */
export function classifyLocalOpenAction(filePath: string): "reveal" | "open" {
  return isExecutablePath(filePath) ? "reveal" : "open";
}

export type NavigationDecision = "allow" | "open_external" | "block";

/**
 * Classify a navigation or `window.open` URL against the local Bobodan origin.
 *
 * - Exact match with `allowedOrigin` -> `"allow"`
 * - Any external `http:` / `https:` URL -> `"open_external"` (delegate to OS browser)
 * - Any other scheme (`file:`, `javascript:`, `data:`, custom schemes) -> `"block"`
 */
export function classifyNavigationUrl(rawUrl: string, allowedOrigin: string): NavigationDecision {
  if (!rawUrl || typeof rawUrl !== "string") return "block";
  let parsed: URL;
  let allowed: URL;
  try {
    parsed = new URL(rawUrl);
    allowed = new URL(allowedOrigin);
  } catch {
    return "block";
  }

  if (parsed.origin === allowed.origin && parsed.protocol === allowed.protocol) {
    return "allow";
  }
  if (parsed.protocol === "http:" || parsed.protocol === "https:") {
    return "open_external";
  }
  return "block";
}

/**
 * Returns true ONLY for `http://127.0.0.1:<backendPort>/api/*` requests.
 * Guarantees `BOBODAN_API_TOKEN` is never attached to third-party origins,
 * different ports, or non-API static/external requests.
 */
export function shouldInjectAuthHeader(rawUrl: string, backendPort: number): boolean {
  if (!Number.isInteger(backendPort) || backendPort <= 0 || backendPort > 65535) {
    return false;
  }
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return false;
  }
  const effectivePort = parsed.port ? Number(parsed.port) : parsed.protocol === "https:" ? 443 : 80;
  return (
    parsed.protocol === "http:" &&
    parsed.hostname === "127.0.0.1" &&
    effectivePort === backendPort &&
    (parsed.pathname === "/api" || parsed.pathname.startsWith("/api/"))
  );
}

/**
 * Inject `Authorization: Bearer <token>` ONLY for `http://127.0.0.1:<port>/api/*`.
 * Strips any existing case-insensitive `authorization` key first so Chromium/Electron
 * never sends duplicate `authorization` + `Authorization` headers (which Starlette
 * joins into `"Bearer tok, Bearer tok"` and rejects with 401).
 */
export function injectAuthHeader(
  requestHeaders: Record<string, string>,
  rawUrl: string,
  backendPort: number,
  token: string,
): Record<string, string> {
  const headers: Record<string, string> = { ...requestHeaders };
  if (!token || !shouldInjectAuthHeader(rawUrl, backendPort)) {
    return headers;
  }
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === "authorization") {
      delete headers[key];
    }
  }
  headers.Authorization = `Bearer ${token}`;
  return headers;
}
