import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";

import {
  clearGpuCrashMarker,
  readGpuCrashMarker,
  recordGpuCrash,
  shouldDisableHardwareAcceleration,
} from "../src/gpuRecovery.ts";
import {
  classifyLocalOpenAction,
  classifyNavigationUrl,
  injectAuthHeader,
  isExecutablePath,
  shouldInjectAuthHeader,
} from "../src/guards.ts";
import {
  buildSidecarSpawnOptions,
  DEFENDER_HARD_ABORT_MS,
  DEFENDER_WARNING_MS,
  evaluateStartupClock,
  FAST_PROBE_INTERVAL_MS,
  nextProbeDelayMs,
  parseServerInfo,
  probeLoopbackHealth,
  SidecarManager,
  STEADY_PROBE_INTERVAL_MS,
} from "../src/sidecar.ts";

const DESKTOP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

describe("desktop/src/guards.ts", () => {
  it("blocks direct execution of Windows executable & script extensions", () => {
    const dangerous = [
      "C:\\Downloads\\setup.exe",
      "run.BAT",
      "script.cmd",
      "payload.ps1",
      "macro.vbs",
      "installer.msi",
      "legacy.com",
      "saver.scr",
      "dropper.js",
      "tool.jar",
      "tricky.exe... ",
    ];
    for (const file of dangerous) {
      assert.equal(isExecutablePath(file), true, file);
      assert.equal(classifyLocalOpenAction(file), "reveal", file);
    }

    for (const safe of ["notes.md", "slides.pptx", "lecture.pdf", "doc.docx", "C# 100%/readme.txt"]) {
      assert.equal(isExecutablePath(safe), false, safe);
      assert.equal(classifyLocalOpenAction(safe), "open", safe);
    }
  });

  it("enforces navigation confinement and protocol filtering", () => {
    const origin = "http://127.0.0.1:45678";
    assert.equal(classifyNavigationUrl("http://127.0.0.1:45678/chat/123", origin), "allow");
    assert.equal(classifyNavigationUrl("https://example.com/docs", origin), "open_external");
    assert.equal(classifyNavigationUrl("http://127.0.0.1:9999/", origin), "open_external");
    assert.equal(classifyNavigationUrl("file:///C:/Windows/win.ini", origin), "block");
    assert.equal(classifyNavigationUrl("javascript:alert(1)", origin), "block");
    assert.equal(classifyNavigationUrl("ms-msdt:/id", origin), "block");
    assert.equal(classifyNavigationUrl("not-a-url", origin), "block");
  });

  it("injects Bearer auth header ONLY for exact 127.0.0.1:<port>/api/* URLs", () => {
    assert.equal(shouldInjectAuthHeader("http://127.0.0.1:43210/api/health", 43210), true);
    assert.equal(shouldInjectAuthHeader("http://127.0.0.1:43210/api/diagnostics/bundle", 43210), true);
    assert.equal(shouldInjectAuthHeader("http://127.0.0.1:43210/assets/index.js", 43210), false);
    assert.equal(shouldInjectAuthHeader("http://127.0.0.1:9999/api/health", 43210), false);
    assert.equal(shouldInjectAuthHeader("http://localhost:43210/api/health", 43210), false);
    assert.equal(shouldInjectAuthHeader("https://evil.example/api/health", 43210), false);
  });

  it("strips existing case-insensitive authorization headers before injecting Bearer token", () => {
    const merged = injectAuthHeader(
      { authorization: "Bearer tok123", AUTHORIZATION: "Bearer old", Accept: "application/json" },
      "http://127.0.0.1:43210/api/diagnostics/bundle",
      43210,
      "tok123",
    );
    const authKeys = Object.keys(merged).filter((k) => k.toLowerCase() === "authorization");
    assert.deepEqual(authKeys, ["Authorization"]);
    assert.equal(merged.Authorization, "Bearer tok123");
    assert.equal(merged.Accept, "application/json");

    // Non-API / external URLs never receive token injection
    const untouched = injectAuthHeader(
      { Accept: "text/html" },
      "https://example.com/api/data",
      43210,
      "tok123",
    );
    assert.equal(untouched.Authorization, undefined);
  });
});

describe("desktop/src/sidecar.ts", () => {
  it("parses valid server-info.json and rejects malformed/partial inputs", () => {
    const parsed = parseServerInfo(
      JSON.stringify({
        port: 51234,
        pid: 9876,
        started_at: "2026-12-29T01:00:00+00:00",
        version: "0.1.0",
        token_required: true,
      }),
    );
    assert.deepEqual(parsed, {
      port: 51234,
      pid: 9876,
      started_at: "2026-12-29T01:00:00+00:00",
      version: "0.1.0",
      token_required: true,
    });

    assert.equal(parseServerInfo("{truncated"), null);
    assert.equal(parseServerInfo(JSON.stringify({ port: 0, pid: 10 })), null);
    assert.equal(parseServerInfo(JSON.stringify({ port: 70000, pid: 10 })), null);
    assert.equal(parseServerInfo(JSON.stringify({ port: 8000, pid: -1 })), null);
  });

  it("implements 5ms first-5s probe cadence and 90s/5min Defender dual clock", () => {
    assert.equal(nextProbeDelayMs(0), FAST_PROBE_INTERVAL_MS);
    assert.equal(nextProbeDelayMs(4999), FAST_PROBE_INTERVAL_MS);
    assert.equal(nextProbeDelayMs(5000), STEADY_PROBE_INTERVAL_MS);

    assert.equal(DEFENDER_WARNING_MS, 90_000);
    assert.equal(DEFENDER_HARD_ABORT_MS, 300_000);
    assert.equal(evaluateStartupClock(10_000, false), "ok");
    assert.equal(evaluateStartupClock(90_000, false), "warn_defender");
    assert.equal(evaluateStartupClock(95_000, true), "ok");
    assert.equal(evaluateStartupClock(300_000, true), "hard_abort");
  });

  it("builds spawn options with windowsHide, stdin watchdog, port 0, and token env", () => {
    const spec = buildSidecarSpawnOptions({
      command: "bobodan-server.exe",
      cwd: "C:\\Bobodan",
      serverInfoPath: "C:\\Users\\test\\.bobodan\\server-info.json",
      apiToken: "abcdef0123456789",
    });
    assert.equal(spec.options.windowsHide, true);
    assert.deepEqual(spec.options.stdio, ["pipe", "pipe", "pipe"]);
    assert.equal(spec.options.env?.BOBODAN_STDIN_WATCHDOG, "1");
    assert.equal(spec.options.env?.BOBODAN_API_TOKEN, "abcdef0123456789");
    assert.ok(spec.args.includes("--port"));
    assert.ok(spec.args.includes("0"));
    assert.ok(spec.args.includes("--server-info"));
  });

  it("probes a real loopback /api/health endpoint directly without proxy interference", async () => {
    const server = http.createServer((req, res) => {
      if (req.url === "/api/health") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      res.writeHead(404);
      res.end();
    });
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    const address = server.address();
    assert.ok(address && typeof address === "object");
    try {
      const ok = await probeLoopbackHealth(address.port);
      assert.equal(ok, true);
    } finally {
      await new Promise((resolve) => server.close(resolve));
    }
  });

  it("fails fast on early sidecar crash via OnSpawn exit handler", async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "bobodan-sidecar-crash-"));
    const manager = new SidecarManager({
      command: process.execPath,
      baseArgs: ["-e", "process.stderr.write('boom-early-exit'); process.exit(42);"],
      cwd: tmpDir,
      serverInfoPath: path.join(tmpDir, "server-info.json"),
      hardAbortMs: 10_000,
    });
    try {
      await assert.rejects(() => manager.start(), /exited prematurely.*42/);
    } finally {
      await manager.shutdown();
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  it("performs 3-stage shutdown cleanly when child exits on stdin EOF", async () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "bobodan-sidecar-ok-"));
    const serverInfoPath = path.join(tmpDir, "server-info.json");
    const mockServerScript = path.join(tmpDir, "mock-sidecar.cjs");
    fs.writeFileSync(
      mockServerScript,
      `
      const fs = require("node:fs");
      const http = require("node:http");
      const infoPath = process.env.BOBODAN_SERVER_INFO;
      const srv = http.createServer((req, res) => {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ ok: true }));
      });
      srv.listen(0, "127.0.0.1", () => {
        const port = srv.address().port;
        fs.writeFileSync(infoPath, JSON.stringify({
          port, pid: process.pid, started_at: new Date().toISOString(),
          version: "0.1.0", token_required: Boolean(process.env.BOBODAN_API_TOKEN),
        }));
      });
      process.stdin.resume();
      process.stdin.on("end", () => process.exit(0));
      `,
      "utf8",
    );

    const manager = new SidecarManager({
      command: process.execPath,
      baseArgs: [mockServerScript],
      cwd: tmpDir,
      serverInfoPath,
      hardAbortMs: 10_000,
    });
    try {
      const info = await manager.start();
      assert.ok(info.port > 0);
      assert.equal(info.token_required, true);
      await manager.shutdown(2_000, 1_000);
      assert.equal(manager.pid, null);
      assert.equal(fs.existsSync(serverInfoPath), false);
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });
});

describe("desktop/src/gpuRecovery.ts", () => {
  it("records, reads, and clears GPU fallback markers", () => {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "bobodan-gpu-"));
    const marker = path.join(tmpDir, "gpu-fallback.flag");
    try {
      assert.equal(shouldDisableHardwareAcceleration(marker), false);
      const first = recordGpuCrash(marker, "child-process-gone:crashed");
      assert.equal(first.disabled, true);
      assert.equal(first.relaunchCount, 1);
      assert.equal(shouldDisableHardwareAcceleration(marker), true);
      assert.equal(readGpuCrashMarker(marker)?.reason, "child-process-gone:crashed");

      const second = recordGpuCrash(marker, "gpu-process-crashed");
      assert.equal(second.relaunchCount, 2);

      clearGpuCrashMarker(marker);
      assert.equal(shouldDisableHardwareAcceleration(marker), false);
    } finally {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });
});

describe("desktop packaging & security static contracts", () => {
  it("enforces Electron security flags, single-instance lock, AUMID, and warm-paper splash", () => {
    const mainSrc = fs.readFileSync(path.join(DESKTOP_ROOT, "src", "main.ts"), "utf8");
    const preloadSrc = fs.readFileSync(path.join(DESKTOP_ROOT, "src", "preload.ts"), "utf8");
    const splashHtml = fs.readFileSync(path.join(DESKTOP_ROOT, "splash.html"), "utf8");

    assert.match(mainSrc, /contextIsolation:\s*true/);
    assert.match(mainSrc, /nodeIntegration:\s*false/);
    assert.match(mainSrc, /sandbox:\s*true/);
    assert.match(mainSrc, /requestSingleInstanceLock\(\)/);
    assert.match(mainSrc, /setAppUserModelId\(/);
    assert.match(mainSrc, /com\.bobodan\.app/);
    assert.match(mainSrc, /will-prevent-unload/);
    assert.match(mainSrc, /will-navigate/);
    assert.match(mainSrc, /setWindowOpenHandler/);
    assert.match(mainSrc, /disableHardwareAcceleration/);
    assert.match(mainSrc, /onBeforeSendHeaders/);

    for (const api of [
      "isDesktop",
      "platform",
      "getApiToken",
      "revealPath",
      "openExternal",
      "notifyReviewReminder",
      "onBackendStatus",
    ]) {
      assert.ok(preloadSrc.includes(api), `preload missing ${api}`);
    }

    assert.ok(splashHtml.includes("#f5f2ec"));
    assert.ok(splashHtml.includes("#2c2a27"));
    assert.ok(splashHtml.includes("200ms"));
  });
});
