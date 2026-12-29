/**
 * Bobodan Windows Electron desktop shell main process (W5-RC-01).
 */

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  Notification,
  session,
  shell,
} from "electron";
import type { Details } from "electron";

import {
  clearGpuCrashMarker,
  readGpuCrashMarker,
  recordGpuCrash,
  shouldDisableHardwareAcceleration,
} from "./gpuRecovery.ts";
import {
  classifyLocalOpenAction,
  classifyNavigationUrl,
  injectAuthHeader,
} from "./guards.ts";
import { SidecarManager } from "./sidecar.ts";
import type { BackendStatusEvent } from "./sidecar.ts";

const APP_USER_MODEL_ID = "com.bobodan.app";
const WARM_PAPER_BG = "#f5f2ec";
const SPLASH_HANDOFF_MS = 200;

const gpuMarkerPath = path.join(app.getPath("userData"), "gpu-fallback.flag");
const softwareRenderingActive = shouldDisableHardwareAcceleration(gpuMarkerPath);
if (softwareRenderingActive) {
  app.disableHardwareAcceleration();
}

// Required on Windows 10/11 so native Toast notifications are never silently dropped.
app.setAppUserModelId(APP_USER_MODEL_ID);

// Single-instance lock: restore existing window if user double-clicks shortcut again.
const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
  process.exit(0);
}

let splashWindow: BrowserWindow | null = null;
let mainWindow: BrowserWindow | null = null;
let sidecar: SidecarManager | null = null;
let allowedOrigin = "";
let backendPort = 0;
let isQuitting = false;
let gpuRelaunchScheduled = false;

function resolveServerInfoPath(): string {
  const home = process.env.BOBODAN_HOME || path.join(os.homedir(), ".bobodan");
  return path.join(home, "server-info.json");
}

function resolveSidecarCommand(): { command: string; baseArgs: string[]; cwd: string } {
  if (app.isPackaged) {
    const backendDir = path.join(process.resourcesPath, "backend");
    const exePath = path.join(backendDir, "bobodan-server.exe");
    return { command: exePath, baseArgs: [], cwd: backendDir };
  }
  const repoRoot = path.resolve(__dirname, "..", "..");
  const venvPython = path.join(repoRoot, ".venv", "Scripts", "python.exe");
  const pythonCmd = fs.existsSync(venvPython) ? venvPython : "python";
  return {
    command: pythonCmd,
    baseArgs: [path.join(repoRoot, "agent.py")],
    cwd: repoRoot,
  };
}

function resolvePreloadPath(): string {
  return path.join(__dirname, "preload.bundle.cjs");
}

function resolveSplashPath(): string {
  return path.resolve(__dirname, "..", "splash.html");
}

function createSplashWindow(): BrowserWindow {
  const win = new BrowserWindow({
    width: 420,
    height: 270,
    frame: false,
    resizable: false,
    movable: true,
    center: true,
    show: true,
    backgroundColor: WARM_PAPER_BG,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  void win.loadFile(resolveSplashPath());
  win.on("closed", () => {
    splashWindow = null;
  });
  return win;
}

function updateSplashStatus(message: string): void {
  if (!splashWindow || splashWindow.isDestroyed()) return;
  const serialized = JSON.stringify(message);
  void splashWindow.webContents
    .executeJavaScript(`window.__setSplashStatus && window.__setSplashStatus(${serialized});`, true)
    .catch(() => undefined);
}

function forwardBackendStatus(event: BackendStatusEvent): void {
  updateSplashStatus(event.message);
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("bobodan:backend-status", event);
  }
}

function installAuthHeaderInjector(port: number, token: string): void {
  session.defaultSession.webRequest.onBeforeSendHeaders((details, callback) => {
    const requestHeaders = injectAuthHeader(details.requestHeaders, details.url, port, token);
    callback({ requestHeaders });
  });
}

function createMainWindow(url: string): BrowserWindow {
  const win = new BrowserWindow({
    width: 1320,
    height: 860,
    minWidth: 960,
    minHeight: 680,
    show: false,
    backgroundColor: WARM_PAPER_BG,
    title: "波波蛋 Bobodan",
    webPreferences: {
      preload: resolvePreloadPath(),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      spellcheck: false,
    },
  });

  // Never allow page `beforeunload` handlers to trap application shutdown.
  win.webContents.on("will-prevent-unload", (event) => {
    event.preventDefault();
  });

  // Navigation guard: keep main window locked to local Bobodan origin.
  win.webContents.on("will-navigate", (event, targetUrl) => {
    const decision = classifyNavigationUrl(targetUrl, allowedOrigin);
    if (decision === "allow") return;
    event.preventDefault();
    if (decision === "open_external") {
      void shell.openExternal(targetUrl);
    }
  });

  // Popup guard: open external http(s) links in OS browser; block everything else.
  win.webContents.setWindowOpenHandler(({ url: targetUrl }) => {
    const decision = classifyNavigationUrl(targetUrl, allowedOrigin);
    if (decision === "open_external") {
      void shell.openExternal(targetUrl);
    }
    return { action: "deny" };
  });

  let handoffDone = false;
  const performSplashHandoff = () => {
    if (handoffDone) return;
    handoffDone = true;
    if (splashWindow && !splashWindow.isDestroyed()) {
      void splashWindow.webContents
        .executeJavaScript("window.__fadeOutSplash && window.__fadeOutSplash();", true)
        .catch(() => undefined);
    }
    win.show();
    win.focus();
    setTimeout(() => {
      if (splashWindow && !splashWindow.isDestroyed()) {
        splashWindow.close();
      }
    }, SPLASH_HANDOFF_MS);
  };

  win.once("ready-to-show", performSplashHandoff);
  win.webContents.once("did-finish-load", () => {
    if (!handoffDone) performSplashHandoff();
    // Clear transient GPU crash marker after a clean load if not in forced fallback.
    if (!softwareRenderingActive && readGpuCrashMarker(gpuMarkerPath)) {
      clearGpuCrashMarker(gpuMarkerPath);
    }
  });

  win.on("closed", () => {
    mainWindow = null;
  });

  void win.loadURL(url);
  return win;
}

function handleGpuFailure(reason: string): void {
  if (gpuRelaunchScheduled || isQuitting) return;
  const existing = readGpuCrashMarker(gpuMarkerPath);
  recordGpuCrash(gpuMarkerPath, reason);
  // Relaunch once into software rendering; avoid infinite relaunch loops.
  if (!softwareRenderingActive && (!existing || existing.relaunchCount < 2)) {
    gpuRelaunchScheduled = true;
    app.relaunch();
    app.exit(0);
  }
}

function registerIpcHandlers(): void {
  ipcMain.handle("bobodan:get-api-token", () => sidecar?.apiToken || "");

  ipcMain.handle("bobodan:reveal-path", (_event, rawPath: string) => {
    const cleaned = String(rawPath || "").trim();
    if (!cleaned || !fs.existsSync(cleaned)) return false;
    // Always reveal in OS file manager; never execute binaries/scripts.
    shell.showItemInFolder(cleaned);
    return true;
  });

  ipcMain.handle("bobodan:open-external", async (_event, rawTarget: string) => {
    const target = String(rawTarget || "").trim();
    if (!target) return false;
    const decision = classifyNavigationUrl(target, allowedOrigin || "http://127.0.0.1:0");
    if (decision === "open_external") {
      await shell.openExternal(target);
      return true;
    }
    if (fs.existsSync(target)) {
      if (classifyLocalOpenAction(target) === "reveal") {
        shell.showItemInFolder(target);
        return true;
      }
      const errMsg = await shell.openPath(target);
      return errMsg === "";
    }
    return false;
  });

  ipcMain.handle(
    "bobodan:notify-review",
    (_event, payload: { title?: string; body?: string; route?: string }) => {
      if (!Notification.isSupported()) return false;
      const notification = new Notification({
        title: String(payload?.title || "波波蛋复习提醒"),
        body: String(payload?.body || "今天有待复习知识点，点此继续学习。"),
      });
      notification.on("click", () => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          if (mainWindow.isMinimized()) mainWindow.restore();
          mainWindow.show();
          mainWindow.focus();
          const route = typeof payload?.route === "string" && payload.route.startsWith("/")
            ? payload.route
            : "/review";
          if (allowedOrigin) {
            void mainWindow.loadURL(`${allowedOrigin}${route}`);
          }
        }
      });
      notification.show();
      return true;
    },
  );
}

app.on("second-instance", () => {
  const target = mainWindow || splashWindow;
  if (!target || target.isDestroyed()) return;
  if (target.isMinimized()) target.restore();
  target.show();
  target.focus();
});

app.on("child-process-gone", (_event, details: Details) => {
  if (details.type === "GPU" && details.reason !== "clean-exit") {
    handleGpuFailure(`child-process-gone:${details.reason}`);
  }
});

// Backwards-compatible listener for older Electron GPU crash events
app.on("gpu-process-crashed" as never, (_event: unknown, killed: boolean) => {
  if (!killed) {
    handleGpuFailure("gpu-process-crashed");
  }
});

app.on("before-quit", (event) => {
  if (isQuitting) return;
  isQuitting = true;
  if (sidecar) {
    event.preventDefault();
    void sidecar.shutdown().finally(() => {
      app.exit(0);
    });
  }
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

void app.whenReady().then(async () => {
  registerIpcHandlers();
  splashWindow = createSplashWindow();

  const launch = resolveSidecarCommand();
  sidecar = new SidecarManager({
    command: launch.command,
    baseArgs: launch.baseArgs,
    cwd: launch.cwd,
    serverInfoPath: resolveServerInfoPath(),
    onStatus: forwardBackendStatus,
  });

  try {
    const info = await sidecar.start();
    backendPort = info.port;
    allowedOrigin = `http://127.0.0.1:${backendPort}`;
    installAuthHeaderInjector(backendPort, sidecar.apiToken);
    mainWindow = createMainWindow(`${allowedOrigin}/`);
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    dialog.showErrorBox(
      "波波蛋启动失败",
      `本地学习引擎未能正常启动：\n\n${message}\n\n请尝试重新打开，或在终端运行 bobodan diagnose --bundle 导出诊断包。`,
    );
    await sidecar.shutdown();
    app.exit(1);
  }
});
