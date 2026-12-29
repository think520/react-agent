import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";

function jsonResponse(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  }));
}

describe("Bobodan app shell", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const path = String(input);
      if (path.endsWith("/api/health")) return jsonResponse({ ok: true });
      if (path.endsWith("/api/settings")) return jsonResponse({
        workspace_name: "study",
        default_provider: "local",
        providers: [{ name: "local", configured: true, model: "study-model" }],
        search_providers: [{ name: "auto", configured: true }, { name: "tavily", configured: false }, { name: "exa", configured: true }],
        mcp_enabled: false,
        skills: [],
        preferences: {
          schema_version: 3,
          revision: 0,
          assistant: { display_name: "Bobodan", teaching_style: "guided", answer_depth: "standard", feedback_strength: "gentle" },
          user: { display_name: "", profile: "", long_term_goal: "" },
          appearance: { reading_font: "lxgw-wenkai", body_font_size: 16, content_width: 720, paper_texture: true, session_density: "comfortable", motion: "system" },
          ai: { default_provider: "local" },
          memory: { enabled: true },
          search: { provider: "auto", permission: "ask", jina_fallback: true },
          skills: { enabled_names: [] },
        },
      });
      if (path.endsWith("/api/libraries")) return jsonResponse({ active_library_id: "library-1", libraries: [{ library_id: "library-1", name: "Study Library", created_at: "", last_opened_at: "", active: true, available: true }] });
      if (path.endsWith("/sync-status")) return jsonResponse({ ok: true, dirty: false, added_count: 0, modified_count: 0, removed_count: 0, total_changes: 0, sample_changes: [], truncated: false });
      if (path.endsWith("/api/kb/tree")) return jsonResponse({ ok: true, tree: { type: "folder", name: "Study Library", path: "", children: [], files: [], material_count: 0, indexed_count: 0, ignored_count: 0, ignored_here: [] } });
      if (path.endsWith("/api/practice/active")) return jsonResponse({ sessions: [] });
      if (path.endsWith("/api/chat/sessions")) return jsonResponse({ sessions: [] });
      if (path.includes("/api/kb/documents")) return jsonResponse({ documents: [] });
      if (path.endsWith("/api/learning/review-queue")) return jsonResponse({ due_concepts: [], wrong_answers: [], weaknesses: [] });
      if (path.endsWith("/api/memory/overview")) return jsonResponse({ knowledge_count: 0, pending_candidate_count: 0 });
      if (path.includes("/api/backup/list")) return jsonResponse({ backups: [] });
      if (path.includes("/api/backup/plan")) return jsonResponse({
        library: { library_id: "library-1", name: "Study Library", is_portable: true },
        library_databases: ["knowledge.db", "bobodan.db"],
        includes_global: true,
        global_items: ["preferences.json"],
        excluded_items: [{ name: "provider.json", reason: "云端 API 密钥与供应商凭证默认不导出" }],
        counts: { materials: 0, questions: 0, notes_and_knowledge: 0, concepts: 0, sessions: 0 },
      });
      if (path.endsWith("/api/graph/legacy/preview")) return jsonResponse({
        detected: true,
        path: "F:/study/.knowledge/graph_store.json",
        concepts: [{ id: "Concept:RAG", name: "RAG" }],
        memories: [{ id: "Memory:偏好", name: "偏好", content: "偏好", quality: "name_only", covered_by_legacy_memory: false, possible_duplicate: null, recommended: true }],
        excluded: { Note: 1 },
        relationships: 0,
      });
      if (path.endsWith("/api/graph/legacy/import")) return jsonResponse({ concept_candidates: [], memory_candidates: [], archived: true });
      throw new Error(`Unexpected request: ${path}`);
    }));
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("does not mistake a failed document load for a brand-new user", async () => {
    // 2026-11-11 审查：资料列表读取失败以前被当成「没有资料」，老用户会被弹出初次设置。
    const realFetch = globalThis.fetch as unknown as (input: RequestInfo | URL) => Promise<Response>;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      if (String(input).includes("/api/kb/documents")) {
        return Promise.resolve(new Response(JSON.stringify({ error: { code: "request_failed", message: "boom" } }), {
          status: 500, headers: { "Content-Type": "application/json" },
        }));
      }
      return realFetch(input);
    }));
    render(<MemoryRouter initialEntries={["/chat"]}><App /></MemoryRouter>);

    expect((await screen.findAllByText("Study Library")).length).toBeGreaterThan(0);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText(/初次设置/)).not.toBeInTheDocument();
    expect(localStorage.getItem("bobodan:onboarding:v1")).not.toBe("complete");
  });

  it("shows the real study navigation and Today state", async () => {
    render(<MemoryRouter initialEntries={["/chat"]}><App /></MemoryRouter>);

    expect(await screen.findByRole("heading", { name: "今天想学点什么？", level: 2 })).toBeInTheDocument();
    // The shell renders the heading before the navigation on a slow machine (this
    // failed on a 2-vCPU CI runner and twice locally under load), so wait for the
    // links instead of racing them with a synchronous query.
    expect((await screen.findAllByRole("link", { name: "对话" })).length).toBeGreaterThan(0);
    expect((await screen.findAllByRole("link", { name: "练习" })).length).toBeGreaterThan(0);
    expect((await screen.findAllByRole("link", { name: "复习" })).length).toBeGreaterThan(0);
    expect((await screen.findAllByRole("link", { name: "资料库" })).length).toBeGreaterThan(0);
    expect((await screen.findAllByText("Study Library")).length).toBeGreaterThan(0);
  });

  it("opens settings from the library profile and restores the deep-linked section", async () => {
    localStorage.setItem("bobodan:onboarding:v1", "complete");
    render(<MemoryRouter initialEntries={["/chat?settings=appearance"]}><App /></MemoryRouter>);

    expect(await screen.findByRole("dialog", { name: "设置" })).toBeInTheDocument();
    expect(screen.getAllByText("界面与阅读").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "关闭设置" }));
    expect(screen.queryByRole("dialog", { name: "设置" })).not.toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "打开设置" }).at(-1)!);
    expect(await screen.findByRole("dialog", { name: "设置" })).toBeInTheDocument();
  });

  it("keeps the settings button useful while the backend is offline", async () => {
    localStorage.setItem("bobodan:onboarding:v1", "complete");
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const path = String(input);
      if (path.endsWith("/api/health") || path.endsWith("/api/settings")) {
        return Promise.resolve(new Response(JSON.stringify({ error: { code: "offline", message: "后端不可用" } }), {
          status: 503,
          headers: { "Content-Type": "application/json" },
        }));
      }
      if (path.endsWith("/api/libraries")) return jsonResponse({ active_library_id: null, libraries: [] });
      throw new Error(`Unexpected request: ${path}`);
    }));

    render(<MemoryRouter initialEntries={["/chat"]}><App /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "打开设置" }));

    const dialog = await screen.findByRole("dialog", { name: "设置" });
    expect(dialog).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "设置暂时不可用" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "重新连接" })).toBeInTheDocument();
  });

  it("requires confirmation before explicitly archiving all legacy graph data", async () => {
    localStorage.setItem("bobodan:onboarding:v1", "complete");

    render(<MemoryRouter initialEntries={["/chat?settings=memory"]}><App /></MemoryRouter>);

    expect(await screen.findByText("旧版知识图谱迁移")).toBeInTheDocument();

    // First click only opens the styled confirmation dialog.
    fireEvent.click(screen.getByRole("button", { name: "全部跳过并归档" }));
    const dialog = await screen.findByRole("dialog", { name: "全部跳过并归档？" });
    await waitFor(() => expect(vi.mocked(fetch)).not.toHaveBeenCalledWith(
      "/api/graph/legacy/import",
      expect.objectContaining({ body: JSON.stringify({ concept_ids: [], memory_ids: [], archive: true }) }),
    ));

    // Confirming inside the dialog performs the archive call.
    fireEvent.click(within(dialog).getByRole("button", { name: "跳过并归档" }));
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledWith(
      "/api/graph/legacy/import",
      expect.objectContaining({ body: JSON.stringify({ concept_ids: [], memory_ids: [], archive: true }) }),
    ));
  });
});
