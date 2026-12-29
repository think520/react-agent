import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useOutletContext } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppShell, type AppOutletContext } from "./AppShell";
import { ProjectSwitcher } from "./ProjectSwitcher";
import { resetChatUiState, setHasUnsentDraft } from "../stores/chatStore";
import { useUiStore } from "../stores/uiStore";
import type { LibrarySummary } from "../types";

const LIBS: LibrarySummary[] = [
  { library_id: "lib-a", name: "机器学习", created_at: "", last_opened_at: "", active: true, available: true },
  { library_id: "lib-b", name: "操作系统", created_at: "", last_opened_at: "", active: false, available: true },
  { library_id: "lib-c", name: "离线目录", created_at: "", last_opened_at: "", active: false, available: false },
];

function jsonResponse(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  resetChatUiState();
});

describe("ProjectSwitcher", () => {
  it("opens, filters projects, switches project, and opens setup", () => {
    const onSwitch = vi.fn();
    const onOpenSetup = vi.fn();

    render(
      <ProjectSwitcher
        variant="composer"
        libraries={LIBS}
        activeLibrary={LIBS[0]}
        onSwitch={onSwitch}
        onOpenSetup={onOpenSetup}
      />,
    );

    const trigger = screen.getByRole("button", { name: /当前学习项目：机器学习/ });
    fireEvent.click(trigger);

    expect(screen.getByRole("dialog", { name: "切换学习项目" })).toBeTruthy();
    expect(screen.getByRole("option", { name: /离线目录/ })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("搜索学习项目"), { target: { value: "操作" } });
    expect(screen.queryByRole("option", { name: /机器学习/ })).toBeNull();
    fireEvent.click(screen.getByRole("option", { name: /操作系统/ }));

    expect(onSwitch).toHaveBeenCalledWith("lib-b");
    expect(screen.queryByRole("dialog", { name: "切换学习项目" })).toBeNull();

    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("button", { name: /新建学习项目 \/ 打开本地文件夹/ }));
    expect(onOpenSetup).toHaveBeenCalledWith({ initialMode: "create" });
  });
});

describe("AppShell project switch guards & cross-page reset", () => {
  let activateCalls: string[] = [];
  let mountCount = 0;

  function FakePage() {
    const { activeLibrary } = useOutletContext<AppOutletContext>();
    const location = useLocation();
    return <div data-testid="page-probe">{`${location.pathname}|${activeLibrary?.library_id || "none"}`}</div>;
  }

  function MountCounterPage() {
    const { activeLibrary } = useOutletContext<AppOutletContext>();
    const [mountedWith] = [activeLibrary?.library_id || "none"];
    mountCount += 1;
    return <div data-testid="km-probe">{`${mountedWith}|mounts:${mountCount}`}</div>;
  }

  beforeEach(() => {
    activateCalls = [];
    mountCount = 0;
    localStorage.setItem("bobodan:onboarding:v1", "complete");
    useUiStore.setState({
      documentScope: ["doc-old"],
      conceptDetailId: "c-old",
      knowledgeContext: null,
      sourceContext: null,
    });
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path.endsWith("/api/health")) return jsonResponse({ ok: true });
      if (path.endsWith("/api/settings")) {
        return jsonResponse({
          workspace_name: "study",
          default_provider: "deepseek",
          providers: [],
          search_providers: [],
          mcp_enabled: false,
          skills: [],
          preferences: {
            schema_version: 4,
            revision: 0,
            assistant: { display_name: "Bobodan", teaching_style: "guided", answer_depth: "standard", feedback_strength: "gentle" },
            user: { display_name: "", profile: "", long_term_goal: "" },
            appearance: { reading_font: "lxgw-wenkai", body_font_size: 16, content_width: 720, paper_texture: true, session_density: "comfortable", motion: "system", theme: "light", contrast: "normal" },
            ai: { default_provider: "deepseek", task_providers: {} },
            wiki: { default_mode: "standard", guide_completed: false, budget: {} },
            memory: { enabled: true },
            search: { provider: "auto", permission: "ask", jina_fallback: true },
            skills: { enabled_names: [] },
          },
        });
      }
      if (path.endsWith("/api/libraries")) {
        return jsonResponse({ active_library_id: "lib-a", libraries: LIBS });
      }
      if (path.includes("/api/libraries/") && path.endsWith("/activate") && init?.method === "POST") {
        const id = path.split("/api/libraries/")[1].replace("/activate", "");
        activateCalls.push(id);
        const found = LIBS.find((item) => item.library_id === id) || LIBS[1];
        return jsonResponse({ ...found, active: true });
      }
      if (path.endsWith("/api/chat/sessions")) return jsonResponse({ sessions: [] });
      if (path.includes("/api/kb/documents")) return jsonResponse({ documents: [] });
      if (path.endsWith("/api/learning/review-queue")) return jsonResponse({ due_concepts: [], wrong_answers: [], weaknesses: [] });
      if (path.endsWith("/api/practice/active")) return jsonResponse({ sessions: [] });
      if (path.includes("/api/graph/concepts/")) {
        return jsonResponse({
          concept: { concept_id: "c-old", name: "旧概念", level: "core", definition: "", aliases: [], note: "" },
          relationships: [],
          evidence: {},
        });
      }
      return jsonResponse({});
    }));
  });

  it("prompts for confirmation when switching projects on /chat with an unsent draft", async () => {
    render(
      <MemoryRouter initialEntries={["/chat/s1"]}>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="chat" element={<FakePage />} />
            <Route path="chat/:sessionId" element={<FakePage />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByTestId("page-probe").textContent).toBe("/chat/s1|lib-a"));
    act(() => setHasUnsentDraft(true));

    fireEvent.click(screen.getByRole("button", { name: /切换学习项目（当前：机器学习）/ }));
    fireEvent.click(screen.getByRole("option", { name: /操作系统/ }));

    expect(await screen.findByText("切换到「操作系统」？")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "留在当前资料库" }));

    await waitFor(() => expect(screen.queryByText("切换到「操作系统」？")).toBeNull());
    expect(activateCalls).toEqual([]);
    expect(screen.getByTestId("page-probe").textContent).toBe("/chat/s1|lib-a");

    // Now confirm switching
    fireEvent.click(screen.getByRole("button", { name: /切换学习项目（当前：机器学习）/ }));
    fireEvent.click(screen.getByRole("option", { name: /操作系统/ }));
    fireEvent.click(await screen.findByRole("button", { name: "切换并开启新对话" }));

    await waitFor(() => expect(activateCalls).toEqual(["lib-b"]));
    await waitFor(() => expect(screen.getByTestId("page-probe").textContent).toBe("/chat|lib-b"));
    expect(useUiStore.getState().documentScope).toEqual([]);
  });

  it("stays on /knowledge-map, resets scoped state, and remounts page via Outlet key", async () => {
    render(
      <MemoryRouter initialEntries={["/knowledge-map"]}>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="knowledge-map" element={<MountCounterPage />} />
            <Route path="chat" element={<FakePage />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByTestId("km-probe").textContent).toContain("lib-a"));
    const mountsBefore = mountCount;

    fireEvent.click(screen.getByRole("button", { name: /切换学习项目（当前：机器学习）/ }));
    fireEvent.click(screen.getByRole("option", { name: /操作系统/ }));

    await waitFor(() => expect(screen.getByTestId("km-probe").textContent).toContain("lib-b"));
    expect(mountCount).toBeGreaterThan(mountsBefore);
    expect(useUiStore.getState().conceptDetailId).toBeNull();
    expect(useUiStore.getState().documentScope).toEqual([]);
  });
});
