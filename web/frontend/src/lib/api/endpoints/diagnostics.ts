/** Diagnostics bundle download endpoint helper (W5-RC-01). */
import { ApiError, getActiveLibraryId } from "../http";

interface DesktopBridgeWindow extends Window {
  bobodanDesktop?: {
    getApiToken?: () => Promise<string | null> | string | null;
  };
}

function parseFilename(disposition: string | null): string {
  if (!disposition) return "bobodan-diagnostics.zip";
  const utf8Match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1]);
    } catch {
      return utf8Match[1];
    }
  }
  const plainMatch = disposition.match(/filename="([^"]+)"/i);
  return plainMatch?.[1] || "bobodan-diagnostics.zip";
}

export async function downloadDiagnosticsBundle(): Promise<{ blob: Blob; filename: string }> {
  const headers = new Headers();
  const libraryId = getActiveLibraryId();
  if (libraryId) headers.set("X-Bobodan-Library-ID", libraryId);
  const desktop = (window as DesktopBridgeWindow).bobodanDesktop;
  if (desktop?.getApiToken) {
    const token = await desktop.getApiToken();
    if (token) headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch("/api/diagnostics/bundle", { headers });
  if (!response.ok) {
    throw new ApiError(`导出失败 (${response.status})`, "diagnostics_export_failed", response.status);
  }
  const blob = await response.blob();
  const filename = parseFilename(response.headers.get("Content-Disposition"));
  return { blob, filename };
}
