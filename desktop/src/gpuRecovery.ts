/**
 * GPU crash / software rendering self-heal persistence helper (W5-RC-01).
 *
 * When Chromium's GPU process crashes on older Windows drivers or AppContainer
 * mismatches, main.ts writes a lightweight flag file before relaunching once
 * with `app.disableHardwareAcceleration()`.
 */

import fs from "node:fs";
import path from "node:path";

export interface GpuFallbackMarker {
  disabled: boolean;
  reason: string;
  recordedAt: string;
  relaunchCount: number;
}

export function readGpuCrashMarker(markerPath: string): GpuFallbackMarker | null {
  try {
    if (!fs.existsSync(markerPath)) return null;
    const raw = fs.readFileSync(markerPath, "utf8");
    const parsed = JSON.parse(raw) as Partial<GpuFallbackMarker>;
    if (!parsed || parsed.disabled !== true) return null;
    return {
      disabled: true,
      reason: String(parsed.reason || "gpu-crash"),
      recordedAt: String(parsed.recordedAt || ""),
      relaunchCount: Number.isFinite(parsed.relaunchCount) ? Number(parsed.relaunchCount) : 1,
    };
  } catch {
    return null;
  }
}

export function shouldDisableHardwareAcceleration(markerPath: string): boolean {
  return readGpuCrashMarker(markerPath) !== null;
}

export function recordGpuCrash(markerPath: string, reason: string): GpuFallbackMarker {
  const existing = readGpuCrashMarker(markerPath);
  const next: GpuFallbackMarker = {
    disabled: true,
    reason: String(reason || "gpu-process-gone"),
    recordedAt: new Date().toISOString(),
    relaunchCount: (existing?.relaunchCount || 0) + 1,
  };
  fs.mkdirSync(path.dirname(markerPath), { recursive: true });
  fs.writeFileSync(markerPath, JSON.stringify(next, null, 2), "utf8");
  return next;
}

export function clearGpuCrashMarker(markerPath: string): void {
  try {
    if (fs.existsSync(markerPath)) {
      fs.unlinkSync(markerPath);
    }
  } catch {
    // Best-effort cleanup only.
  }
}
