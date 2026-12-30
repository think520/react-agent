import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { RuntimeStatus } from "../../../types";
import { StatusSection } from "./StatusSection";

const MOCK_STATUS: RuntimeStatus = {
  backend: "connected",
  version: "0.1.0",
  active_library: null,
  providers: { configured: 1, available: 4, default: "deepseek" },
  search: {
    permission: "ask",
    default: "auto",
    tavily_configured: false,
    exa_configured: false,
    jina_fallback: true,
  },
  knowledge: { state: "ready", documents: 3 },
  retrieval: {
    effective_mode: "fts_only",
    embedding_available: false,
    active_provider: "local",
    active_model: "",
    vector_indexed: 0,
    documents: 3,
  },
  memory: { enabled: true },
  skills: { enabled: 4, available: 5 },
};

describe("StatusSection diagnostics export", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders runtime status and exports a redacted diagnostic ZIP on click", async () => {
    const blob = new Blob(["PK\x03\x04"], { type: "application/zip" });
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce({
      ok: true,
      status: 200,
      headers: new Headers({
        "Content-Type": "application/zip",
        "Content-Disposition": 'attachment; filename="bobodan-diagnostics-20261229.zip"',
      }),
      blob: async () => blob,
    } as unknown as Response);
    const createObjectURLSpy = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:diag-1");
    const revokeObjectURLSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const scheduled: Array<() => void> = [];
    const origSetTimeout = window.setTimeout.bind(window);
    const setTimeoutSpy = vi.spyOn(window, "setTimeout").mockImplementation(((fn: TimerHandler, delay?: number) => {
      if (typeof fn === "function" && delay === 60_000) {
        scheduled.push(fn as () => void);
        return 1 as unknown as number;
      }
      return origSetTimeout(fn, delay);
    }) as typeof window.setTimeout);

    render(<StatusSection runtimeStatus={MOCK_STATUS} />);

    expect(screen.getByText("0.1.0")).toBeTruthy();
    const button = screen.getByRole("button", { name: /一键导出脱敏诊断包/ });
    fireEvent.click(button);

    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toContain("bobodan-diagnostics-20261229.zip");
    });
    expect(fetchSpy).toHaveBeenCalledWith("/api/diagnostics/bundle", expect.objectContaining({ headers: expect.any(Headers) }));
    expect(createObjectURLSpy).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    // Must NOT revoke synchronously right after click (would abort async Blob download in Chromium/Electron)
    expect(revokeObjectURLSpy).not.toHaveBeenCalled();
    expect(scheduled).toHaveLength(1);
    scheduled[0]();
    expect(revokeObjectURLSpy).toHaveBeenCalledWith("blob:diag-1");
    expect(setTimeoutSpy).toHaveBeenCalledWith(expect.any(Function), 60_000);
  });

  it("surfaces a readable alert when export fails", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("boom", { status: 500 }));

    render(<StatusSection runtimeStatus={MOCK_STATUS} />);
    fireEvent.click(screen.getByRole("button", { name: /一键导出脱敏诊断包/ }));

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain("500");
    });
  });
});
