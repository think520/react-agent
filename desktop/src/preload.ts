/**
 * Electron sandboxed preload bridge (`window.bobodanDesktop`).
 *
 * Bundled into a single CommonJS file `desktop/dist/preload.bundle.cjs` via
 * `desktop/vite.config.preload.js`. Runs under:
 *   contextIsolation: true, nodeIntegration: false, sandbox: true
 */

import { contextBridge, ipcRenderer } from "electron";
import type { IpcRendererEvent } from "electron";

export interface ReviewReminderPayload {
  title: string;
  body: string;
  route?: string;
}

export interface BackendStatusPayload {
  phase: "starting" | "slow_start" | "ready" | "error" | "stopped";
  message: string;
  port?: number;
}

const bobodanDesktop = {
  isDesktop: true as const,
  platform: process.platform,
  getApiToken: (): Promise<string> => ipcRenderer.invoke("bobodan:get-api-token"),
  revealPath: (filePath: string): Promise<boolean> =>
    ipcRenderer.invoke("bobodan:reveal-path", String(filePath || "")),
  openExternal: (url: string): Promise<boolean> =>
    ipcRenderer.invoke("bobodan:open-external", String(url || "")),
  notifyReviewReminder: (payload: ReviewReminderPayload): Promise<boolean> =>
    ipcRenderer.invoke("bobodan:notify-review", {
      title: String(payload?.title || "波波蛋复习提醒"),
      body: String(payload?.body || ""),
      route: typeof payload?.route === "string" ? payload.route : "/review",
    }),
  onBackendStatus: (listener: (status: BackendStatusPayload) => void): (() => void) => {
    const wrapped = (_event: IpcRendererEvent, status: BackendStatusPayload) => {
      listener(status);
    };
    ipcRenderer.on("bobodan:backend-status", wrapped);
    return () => {
      ipcRenderer.removeListener("bobodan:backend-status", wrapped);
    };
  },
};

contextBridge.exposeInMainWorld("bobodanDesktop", bobodanDesktop);
