import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useAppearanceSync } from "../../hooks/useAppearanceSync";
import type { SettingsSummary } from "../../types";
import { getApiToken, request, setActiveLibraryId } from "./http";
import { fetchDocumentRawText } from "./transport";

type DesktopWindow = Window & {
  bobodanDesktop?: {
    apiToken?: string;
    getApiToken?: () => string | Promise<string>;
  };
};

beforeEach(() => {
  localStorage.clear();
  setActiveLibraryId(null);
  delete (window as DesktopWindow).bobodanDesktop;
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  delete (window as DesktopWindow).bobodanDesktop;
});

describe("desktop Bearer token propagation", () => {
  it("reads token from bobodanDesktop.apiToken or getApiToken() and attaches Authorization header", async () => {
    const seen: Array<{ url: string; auth: string | null }> = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      seen.push({ url: String(input), auth: headers.get("Authorization") });
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }));
    }));

    expect(getApiToken()).toBe("");
    await request("/api/settings");
    expect(seen[0].auth).toBeNull();

    (window as DesktopWindow).bobodanDesktop = { apiToken: "desktop-tok-1" };
    expect(getApiToken()).toBe("desktop-tok-1");
    await request("/api/settings");
    expect(seen[1].auth).toBe("Bearer desktop-tok-1");

    (window as DesktopWindow).bobodanDesktop = { getApiToken: () => "desktop-tok-2" };
    expect(getApiToken()).toBe("desktop-tok-2");
    await fetchDocumentRawText("doc-1");
    expect(seen[2].auth).toBe("Bearer desktop-tok-2");
  });

  it("awaits and caches async Electron preload getApiToken(): Promise<string> once across requests", async () => {
    const seen: Array<{ url: string; auth: string | null }> = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      seen.push({ url: String(input), auth: headers.get("Authorization") });
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }));
    }));

    const getApiTokenIpc = vi.fn(() => Promise.resolve("tok-async"));
    (window as DesktopWindow).bobodanDesktop = { getApiToken: getApiTokenIpc };

    await Promise.all([
      request("/api/settings"),
      fetchDocumentRawText("doc-async"),
    ]);
    await request("/api/libraries");

    // Resolved token is cached after a single IPC call and returned synchronously thereafter.
    expect(getApiTokenIpc).toHaveBeenCalledTimes(1);
    expect(getApiToken()).toBe("tok-async");
    expect(seen.map((s) => s.auth)).toEqual([
      "Bearer tok-async",
      "Bearer tok-async",
      "Bearer tok-async",
    ]);
  });

  it("loads custom reading fonts via authenticated ArrayBuffer into FontFace", async () => {
    (window as DesktopWindow).bobodanDesktop = { apiToken: "font-secret-token" };
    const fontBytes = new Uint8Array([119, 79, 70, 50, 0, 1, 0, 0]);
    const fetchSpy = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      expect(headers.get("Authorization")).toBe("Bearer font-secret-token");
      return Promise.resolve(new Response(fontBytes, { status: 200 }));
    });
    vi.stubGlobal("fetch", fetchSpy);

    const constructed: Array<{ family: string; source: unknown }> = [];
    class FakeFontFace {
      constructor(public family: string, public source: unknown) {
        constructed.push({ family, source });
      }
      load = vi.fn().mockResolvedValue(this);
    }
    vi.stubGlobal("FontFace", FakeFontFace);
    const addedFaces: unknown[] = [];
    Object.defineProperty(document, "fonts", {
      configurable: true,
      value: {
        add: (f: unknown) => addedFaces.push(f),
        delete: vi.fn(),
      },
    });

    const settings: SettingsSummary = {
      workspace_name: "study",
      default_provider: "deepseek",
      providers: [],
      search_providers: [],
      mcp_enabled: false,
      skills: [],
      preferences: {
        schema_version: 4,
        revision: 1,
        assistant: { display_name: "Bobodan", teaching_style: "guided", answer_depth: "standard", feedback_strength: "gentle" },
        user: { display_name: "", profile: "", long_term_goal: "" },
        appearance: {
          reading_font: "custom",
          custom_font_family: "MyKai",
          custom_font_file: "abc123_mykai.woff2",
          body_font_size: 16,
          content_width: 720,
          paper_texture: true,
          session_density: "comfortable",
          motion: "system",
          theme: "light",
          contrast: "normal",
        },
        ai: { default_provider: "deepseek" },
        memory: { enabled: true },
        search: { provider: "auto", permission: "ask", jina_fallback: true },
        skills: { enabled_names: [] },
      },
    };

    function Probe() {
      useAppearanceSync(settings);
      return null;
    }

    render(<Probe />);
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledTimes(1);
      expect(constructed.length).toBe(1);
    });
    expect(constructed[0].family).toBe("BobodanCustomReading");
    expect(constructed[0].source).toBeInstanceOf(ArrayBuffer);
    expect(addedFaces.length).toBe(1);
  });
});
