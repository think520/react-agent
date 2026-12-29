/**
 * Python sidecar lifecycle manager & pure startup/probe helpers (W5-RC-01).
 *
 * Implements:
 * - Per-launch 256-bit `BOBODAN_API_TOKEN` generation
 * - `windowsHide: true`, `BOBODAN_STDIN_WATCHDOG=1`, `--port 0`, `--server-info <path>`
 * - Immediate `OnSpawn` early-exit tracking (fails fast instead of hanging 5 minutes)
 * - 5ms high-frequency direct-loopback `http.request` health probe for the first 5s
 *   (bypasses Clash/v2rayN/WinINet HTTP proxies completely)
 * - Defender dual-clock timeout: 90s first-stage warning -> 5min hard abort
 * - 3-stage `before-quit` shutdown: stdin EOF -> graceful terminate -> forced kill
 */

import { spawn } from "node:child_process";
import type { ChildProcess, SpawnOptions } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";

export const FAST_PROBE_WINDOW_MS = 5_000;
export const FAST_PROBE_INTERVAL_MS = 5;
export const STEADY_PROBE_INTERVAL_MS = 100;
export const DEFENDER_WARNING_MS = 90_000;
export const DEFENDER_HARD_ABORT_MS = 300_000;

export interface ServerInfo {
  port: number;
  pid: number;
  started_at: string;
  version: string;
  token_required: boolean;
}

export type StartupClockState = "ok" | "warn_defender" | "hard_abort";

export interface BackendStatusEvent {
  phase: "starting" | "slow_start" | "ready" | "error" | "stopped";
  message: string;
  port?: number;
}

export function generateApiToken(): string {
  return crypto.randomBytes(32).toString("hex");
}

export function parseServerInfo(raw: string): ServerInfo | null {
  if (!raw || typeof raw !== "string") return null;
  let parsed: Record<string, unknown>;
  try {
    parsed = JSON.parse(raw) as Record<string, unknown>;
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object") return null;

  const port = Number(parsed.port);
  const pid = Number(parsed.pid);
  if (!Number.isInteger(port) || port <= 0 || port > 65535) return null;
  if (!Number.isInteger(pid) || pid <= 0) return null;

  return {
    port,
    pid,
    started_at: typeof parsed.started_at === "string" ? parsed.started_at : "",
    version: typeof parsed.version === "string" ? parsed.version : "",
    token_required: Boolean(parsed.token_required),
  };
}

export function nextProbeDelayMs(elapsedMs: number): number {
  return elapsedMs < FAST_PROBE_WINDOW_MS ? FAST_PROBE_INTERVAL_MS : STEADY_PROBE_INTERVAL_MS;
}

export function evaluateStartupClock(
  elapsedMs: number,
  warningEmitted: boolean,
  warningMs: number = DEFENDER_WARNING_MS,
  hardAbortMs: number = DEFENDER_HARD_ABORT_MS,
): StartupClockState {
  if (elapsedMs >= hardAbortMs) return "hard_abort";
  if (!warningEmitted && elapsedMs >= warningMs) return "warn_defender";
  return "ok";
}

/**
 * Direct loopback health probe using Node's `http.request` with `host: "127.0.0.1"`.
 * Node's built-in `http` client ignores `HTTP_PROXY`/`ALL_PROXY`/system proxies,
 * preventing Clash/v2rayN/corporate proxy rules from intercepting local probes.
 */
export function probeLoopbackHealth(port: number, timeoutMs: number = 1_500): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.request(
      {
        host: "127.0.0.1",
        port,
        path: "/api/health",
        method: "GET",
        agent: new http.Agent({ keepAlive: false }),
        timeout: timeoutMs,
      },
      (res) => {
        let body = "";
        res.setEncoding("utf8");
        res.on("data", (chunk) => {
          if (body.length < 1024) body += chunk;
        });
        res.on("end", () => {
          if (res.statusCode !== 200) {
            resolve(false);
            return;
          }
          try {
            const parsed = JSON.parse(body) as { ok?: unknown };
            resolve(parsed.ok === true);
          } catch {
            resolve(true);
          }
        });
      },
    );
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
    req.on("error", () => {
      resolve(false);
    });
    req.end();
  });
}

export interface SidecarSpawnConfig {
  command: string;
  baseArgs?: string[];
  cwd: string;
  serverInfoPath: string;
  apiToken: string;
  extraEnv?: Record<string, string | undefined>;
}

export function buildSidecarSpawnOptions(config: SidecarSpawnConfig): {
  command: string;
  args: string[];
  options: SpawnOptions;
} {
  const args = [
    ...(config.baseArgs || []),
    "web",
    "--host",
    "127.0.0.1",
    "--port",
    "0",
    "--no-browser",
    "--server-info",
    config.serverInfoPath,
  ];

  const env: NodeJS.ProcessEnv = {
    ...process.env,
    ...(config.extraEnv || {}),
    BOBODAN_STDIN_WATCHDOG: "1",
    BOBODAN_API_TOKEN: config.apiToken,
    BOBODAN_SERVER_INFO: config.serverInfoPath,
    PYTHONUTF8: "1",
    PYTHONIOENCODING: "utf-8",
  };

  return {
    command: config.command,
    args,
    options: {
      cwd: config.cwd,
      env,
      windowsHide: true,
      stdio: ["pipe", "pipe", "pipe"],
    },
  };
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function waitForExit(child: ChildProcess, timeoutMs: number): Promise<boolean> {
  if (child.exitCode !== null || child.signalCode !== null) {
    return Promise.resolve(true);
  }
  return new Promise((resolve) => {
    let settled = false;
    const done = (exited: boolean) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      child.off("exit", onExit);
      resolve(exited);
    };
    const onExit = () => done(true);
    const timer = setTimeout(() => done(false), timeoutMs);
    child.once("exit", onExit);
  });
}

function forceKillProcessTree(child: ChildProcess): Promise<void> {
  const pid = child.pid;
  if (!pid || child.exitCode !== null) return Promise.resolve();
  if (process.platform === "win32") {
    return new Promise((resolve) => {
      const killer = spawn("taskkill", ["/PID", String(pid), "/T", "/F"], {
        windowsHide: true,
        stdio: "ignore",
      });
      killer.once("exit", () => resolve());
      killer.once("error", () => {
        try {
          child.kill("SIGKILL");
        } catch {
          // ignore
        }
        resolve();
      });
    });
  }
  try {
    child.kill("SIGKILL");
  } catch {
    // ignore
  }
  return Promise.resolve();
}

export interface SidecarManagerOptions {
  command: string;
  baseArgs?: string[];
  cwd: string;
  serverInfoPath: string;
  apiToken?: string;
  extraEnv?: Record<string, string | undefined>;
  warningMs?: number;
  hardAbortMs?: number;
  onStatus?: (event: BackendStatusEvent) => void;
}

export class SidecarManager {
  readonly apiToken: string;
  readonly serverInfoPath: string;
  private readonly opts: SidecarManagerOptions;
  private child: ChildProcess | null = null;
  private serverInfo: ServerInfo | null = null;
  private stderrTail: string[] = [];
  private earlyExitReason: string | null = null;
  private stopping = false;

  constructor(opts: SidecarManagerOptions) {
    this.opts = opts;
    this.apiToken = opts.apiToken || generateApiToken();
    this.serverInfoPath = opts.serverInfoPath;
  }

  get port(): number | null {
    return this.serverInfo ? this.serverInfo.port : null;
  }

  get pid(): number | null {
    return this.child?.pid ?? null;
  }

  get recentStderr(): string {
    return this.stderrTail.join("");
  }

  private emitStatus(event: BackendStatusEvent): void {
    this.opts.onStatus?.(event);
  }

  async start(): Promise<ServerInfo> {
    this.stopping = false;
    this.earlyExitReason = null;
    this.serverInfo = null;
    this.stderrTail = [];

    fs.mkdirSync(path.dirname(this.serverInfoPath), { recursive: true });
    try {
      if (fs.existsSync(this.serverInfoPath)) {
        fs.unlinkSync(this.serverInfoPath);
      }
    } catch {
      // ignore stale cleanup errors
    }

    const spec = buildSidecarSpawnOptions({
      command: this.opts.command,
      baseArgs: this.opts.baseArgs,
      cwd: this.opts.cwd,
      serverInfoPath: this.serverInfoPath,
      apiToken: this.apiToken,
      extraEnv: this.opts.extraEnv,
    });

    this.emitStatus({ phase: "starting", message: "正在启动本地学习引擎…" });

    const child = spawn(spec.command, spec.args, spec.options);
    this.child = child;

    // OnSpawn early-exit registration: capture spawn errors & immediate crashes
    // before entering the health probe loop so we never wait 5 minutes on a dead child.
    child.on("error", (err) => {
      this.earlyExitReason = `Sidecar spawn error: ${err.message}`;
    });
    child.on("exit", (code, signal) => {
      if (!this.stopping) {
        this.earlyExitReason = `Sidecar exited prematurely (code=${String(code)}, signal=${String(signal)})`;
      }
    });
    child.stderr?.setEncoding("utf8");
    child.stderr?.on("data", (chunk: string) => {
      this.stderrTail.push(chunk);
      if (this.stderrTail.length > 40) {
        this.stderrTail.shift();
      }
    });
    // Drain stdout so child process never blocks on a full pipe buffer
    child.stdout?.resume();

    const startedAt = Date.now();
    const warningMs = this.opts.warningMs ?? DEFENDER_WARNING_MS;
    const hardAbortMs = this.opts.hardAbortMs ?? DEFENDER_HARD_ABORT_MS;
    let warningEmitted = false;

    while (true) {
      if (this.earlyExitReason) {
        const detail = this.recentStderr.trim().slice(-400);
        const msg = detail ? `${this.earlyExitReason}\n${detail}` : this.earlyExitReason;
        this.emitStatus({ phase: "error", message: msg });
        throw new Error(msg);
      }

      const elapsed = Date.now() - startedAt;
      const clockState = evaluateStartupClock(elapsed, warningEmitted, warningMs, hardAbortMs);
      if (clockState === "warn_defender") {
        warningEmitted = true;
        this.emitStatus({
          phase: "slow_start",
          message: "首次启动较慢（Windows 安全中心可能正在扫描本地引擎），请稍候…",
        });
      } else if (clockState === "hard_abort") {
        await this.shutdown();
        const msg = `本地学习引擎在 ${Math.round(hardAbortMs / 1000)} 秒内未就绪，已中止启动。`;
        this.emitStatus({ phase: "error", message: msg });
        throw new Error(msg);
      }

      if (fs.existsSync(this.serverInfoPath)) {
        try {
          const raw = fs.readFileSync(this.serverInfoPath, "utf8");
          const parsed = parseServerInfo(raw);
          if (parsed && (!child.pid || parsed.pid === child.pid)) {
            const healthy = await probeLoopbackHealth(parsed.port);
            if (healthy) {
              this.serverInfo = parsed;
              this.emitStatus({
                phase: "ready",
                message: "本地学习引擎已就绪",
                port: parsed.port,
              });
              return parsed;
            }
          }
        } catch {
          // File may still be replacing; retry on next tick.
        }
      }

      await sleep(nextProbeDelayMs(elapsed));
    }
  }

  /**
   * 3-stage deterministic shutdown:
   * 1. Close stdin pipe -> triggers `BOBODAN_STDIN_WATCHDOG=1` EOF immediate clean exit
   * 2. Send graceful terminate signal (`SIGTERM`)
   * 3. Force kill process tree (`taskkill /T /F` on Windows / `SIGKILL` on POSIX)
   */
  async shutdown(stage1Ms: number = 2_500, stage2Ms: number = 2_000): Promise<void> {
    this.stopping = true;
    const child = this.child;
    if (!child) return;

    // Stage 1: Close piped stdin so Python watchdog exits cleanly with zero orphans
    try {
      if (child.stdin && !child.stdin.destroyed) {
        child.stdin.end();
        child.stdin.destroy();
      }
    } catch {
      // ignore
    }

    if (await waitForExit(child, stage1Ms)) {
      this.cleanupAfterExit();
      return;
    }

    // Stage 2: Graceful signal
    try {
      child.kill("SIGTERM");
    } catch {
      // ignore
    }

    if (await waitForExit(child, stage2Ms)) {
      this.cleanupAfterExit();
      return;
    }

    // Stage 3: Force kill process tree
    await forceKillProcessTree(child);
    await waitForExit(child, 1_500);
    this.cleanupAfterExit();
  }

  private cleanupAfterExit(): void {
    this.child = null;
    this.serverInfo = null;
    try {
      if (fs.existsSync(this.serverInfoPath)) {
        fs.unlinkSync(this.serverInfoPath);
      }
    } catch {
      // ignore
    }
    this.emitStatus({ phase: "stopped", message: "本地学习引擎已停止" });
  }
}
