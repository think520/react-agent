import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import { CommandPalette, recordRecentSession } from "./CommandPalette";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      memoryKnowledge: vi.fn(),
    },
  };
});

beforeEach(() => {
  localStorage.clear();
  vi.mocked(api.memoryKnowledge).mockResolvedValue({ items: [] });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
});

describe("CommandPalette (Alma Ctrl+K + recent-5)", () => {
  it("lists recent sessions first excluding current session and jumps immediately on Enter", async () => {
    recordRecentSession("s-old");
    recordRecentSession("s-prev");
    recordRecentSession("s-curr");
    const onNavigate = vi.fn();
    const onClose = vi.fn();

    render(
      <CommandPalette
        sessions={[
          { chat_session_id: "s-curr", name: "当前会话", name_source: "manual", created_at: "", last_active: "", message_count: 4 },
          { chat_session_id: "s-prev", name: "中值定理证明", name_source: "manual", created_at: "", last_active: "", message_count: 6 },
          { chat_session_id: "s-old", name: "特征值复习", name_source: "manual", created_at: "", last_active: "", message_count: 2 },
        ]}
        documents={[]}
        activeSessionId="s-curr"
        onNavigate={onNavigate}
        onNewChat={vi.fn()}
        onOpenSettings={vi.fn()}
        onClose={onClose}
      />,
    );

    const options = screen.getAllByRole("option");
    expect(options[0]).toHaveTextContent("中值定理证明");
    expect(screen.queryByText("当前会话")).toBeNull();

    fireEvent.keyDown(screen.getByLabelText("快速切换搜索"), { key: "Enter" });
    expect(onClose).toHaveBeenCalled();
    expect(onNavigate).toHaveBeenCalledWith("/chat/s-prev");
  });
});
