import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ContextPanel, type ContextPanelView } from "./ContextPanel";
import { ancestorFoldersForDocument } from "../LibraryTree";
import { resetChatUiState, useChatUiStore } from "../../stores/chatStore";
import { useUiStore } from "../../stores/uiStore";
import type { KnowledgeTree } from "../../lib/api";

const TREE: KnowledgeTree = {
  type: "folder",
  name: "机器学习",
  path: "",
  material_count: 2,
  indexed_count: 2,
  ignored_count: 0,
  ignored_here: [],
  files: [
    {
      type: "file",
      name: "01-梯度下降.md",
      path: "01-梯度下降.md",
      size: 1200,
      modified_at: "2026-12-20T00:00:00Z",
      indexed: true,
      document_id: "doc-1",
      title: "梯度下降讲义",
      extraction_status: "complete",
      chunk_count: 4,
    },
  ],
  children: [
    {
      type: "folder",
      name: "02-线性代数",
      path: "02-线性代数",
      material_count: 1,
      indexed_count: 1,
      ignored_count: 0,
      ignored_here: [],
      children: [],
      files: [
        {
          type: "file",
          name: "特征值分解.md",
          path: "02-线性代数/特征值分解.md",
          size: 980,
          modified_at: "2026-12-21T00:00:00Z",
          indexed: true,
          document_id: "doc-2",
          title: "特征值分解",
          extraction_status: "complete",
          chunk_count: 3,
        },
      ],
    },
  ],
};

function jsonResponse(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  }));
}

function makeView(overrides: Partial<ContextPanelView> = {}): ContextPanelView {
  return {
    contextOpen: true,
    desktop: true,
    wideDesktop: true,
    leftOpen: true,
    rightAutoCollapsed: false,
    setPreview: vi.fn(),
    setPanelOpen: vi.fn(),
    setContextOpen: vi.fn(),
    activeLibrary: { library_id: "lib-1", name: "机器学习", created_at: "", last_opened_at: "", active: true, available: true },
    documents: [
      { document_id: "doc-1", source: "01-梯度下降.md", title: "梯度下降讲义", kind: "document", collection: "material", content_role: "content" },
      { document_id: "doc-2", source: "02-线性代数/特征值分解.md", title: "特征值分解", kind: "document", collection: "material", content_role: "content" },
    ],
    documentImportVersion: 0,
    documentImporting: false,
    selectedDocumentIds: [],
    toggleDocumentScope: vi.fn(),
    setDocumentScope: vi.fn(),
    clearDocumentScope: vi.fn(),
    startDocumentImport: vi.fn(),
    importDroppedFiles: vi.fn(),
    reloadScopedData: vi.fn().mockResolvedValue(undefined),
    knowledgeContext: null,
    sourceContext: {
      kind: "local",
      sources: [
        {
          source_id: "S111111",
          source_type: "local",
          document_id: "doc-2",
          chunk_id: "chunk-2",
          title: "特征值分解",
          heading: "谱定理",
          excerpt: "实对称矩阵一定可以正交对角化。",
        },
      ],
    },
    openMapForConcept: vi.fn(),
    ...overrides,
  };
}

let createdNotes: Array<Record<string, unknown>> = [];
let mockNoteItems: Array<Record<string, unknown>> = [];

beforeEach(() => {
  createdNotes = [];
  mockNoteItems = [
    {
      id: "note-related",
      scope: "library",
      kind: "course_insight",
      title: "学习率直觉笔记",
      content: "步长太大容易震荡。",
      pinned: false,
      revision: 1,
      references: [{ document_id: "doc-1", title: "梯度下降讲义" }],
      updated_at: "2026-12-22T00:00:00Z",
    },
    {
      id: "note-global",
      scope: "global",
      kind: "study_habit",
      title: "推导先画几何图",
      content: "先看几何意义再做代数推导。",
      pinned: true,
      revision: 1,
      references: [],
      updated_at: "2026-12-20T00:00:00Z",
    },
  ];
  localStorage.clear();
  resetChatUiState();
  useUiStore.setState({
    workspaceTab: "files",
    workspacePreview: null,
    workspaceListCollapsed: false,
    documentScope: [],
  });
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (path.endsWith("/api/kb/tree")) return jsonResponse({ ok: true, tree: TREE });
    if (path.endsWith("/api/libraries/lib-1/sync-status")) {
      return jsonResponse({
        ok: true,
        dirty: true,
        added_count: 1,
        modified_count: 1,
        removed_count: 0,
        total_changes: 2,
        sample_changes: ["03-new.md", "01-梯度下降.md"],
        truncated: false,
      });
    }
    if (path.endsWith("/api/libraries/lib-1/sync") && init?.method === "POST") {
      return jsonResponse({
        ok: true,
        scanned_files: 3,
        updated_files: 2,
        changed_files: 1,
        error_files: 0,
        errors: [],
        extraction_counts: {},
        added_files: ["03-new.md"],
        removed_files: [],
        duplicates_cleaned: [],
        pending_removal: [],
        skipped_files: [],
        scan_incomplete: false,
        incomplete_reasons: [],
      });
    }
    if (path.includes("/api/memory/knowledge/by-document/doc-1")) {
      return jsonResponse({
        items: mockNoteItems.filter((item) =>
          Array.isArray(item.references)
          && (item.references as Array<{ document_id?: string }>).some((ref) => ref.document_id === "doc-1"),
        ),
      });
    }
    if (path.includes("/api/memory/knowledge") && init?.method === "POST") {
      const payload = JSON.parse(String(init.body || "{}"));
      createdNotes.push(payload);
      const created = {
        id: `note-new-${createdNotes.length}`,
        scope: payload.scope || "library",
        kind: payload.kind || "course_insight",
        title: payload.title,
        content: payload.content,
        pinned: false,
        revision: 1,
        references: payload.references || [],
        updated_at: "2026-12-25T10:00:00Z",
      };
      mockNoteItems = [created, ...mockNoteItems];
      return jsonResponse({ item: created });
    }
    if (path.includes("/api/memory/knowledge")) {
      return jsonResponse({ items: mockNoteItems });
    }
    if (path.includes("/api/kb/documents/doc-")) {
      return jsonResponse({
        document: { document_id: "doc-1", source: "01-梯度下降.md", title: "梯度下降讲义", kind: "document", collection: "material" },
        sections: [{ chunk_id: "chunk-1", heading: "概述", text: "沿负梯度方向迭代更新。" }],
      });
    }
    if (path.includes("/anchors")) return jsonResponse({ anchors: [], count: 0 });
    return jsonResponse({});
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("Chat 3-tab right workspace (ContextPanel)", () => {
  it("computes ancestor folder paths for Obsidian-style Auto-Reveal", () => {
    expect(ancestorFoldersForDocument(TREE, "doc-2")).toEqual(["02-线性代数"]);
    expect(ancestorFoldersForDocument(TREE, "doc-1")).toEqual([]);
  });

  it("renders Files tab tree, supports @ reference, scope toggle, and inline preview", async () => {
    const toggleScope = vi.fn();
    render(
      <MemoryRouter>
        <ContextPanel view={makeView({ toggleDocumentScope: toggleScope })} />
      </MemoryRouter>,
    );

    expect(await screen.findByText("01-梯度下降.md")).toBeTruthy();
    expect(screen.getByRole("tab", { name: /本轮依据/ }).textContent).toContain("1");

    // @ reference button inserts into chatStore
    fireEvent.click(screen.getByRole("button", { name: "在对话中引用 01-梯度下降.md" }));
    expect(useChatUiStore.getState().references).toEqual([
      { type: "document", id: "doc-1", title: "梯度下降讲义", collection: "material" },
    ]);

    // Scope toggle button calls toggleDocumentScope
    fireEvent.click(screen.getByRole("button", { name: "将 01-梯度下降.md 加入本轮参考范围" }));
    expect(toggleScope).toHaveBeenCalledWith("doc-1");

    // Clicking the file opens inline document preview without leaving chat
    fireEvent.click(screen.getByText("01-梯度下降.md"));
    expect(await screen.findByLabelText("资料原文同屏预览")).toBeTruthy();
  });

  it("pins related notes for the previewed document and persists quick-capture notes", async () => {
    act(() => {
      useUiStore.setState({
        workspaceTab: "notes",
        workspacePreview: { kind: "document", documentId: "doc-1", title: "梯度下降讲义", collection: "material" },
      });
    });

    render(
      <MemoryRouter>
        <ContextPanel view={makeView()} />
      </MemoryRouter>,
    );

    expect(await screen.findByText("当前资料相关笔记（1）")).toBeTruthy();
    expect(screen.getByText("学习率直觉笔记")).toBeTruthy();
    expect(screen.getByText("推导先画几何图")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("速记标题"), {
      target: { value: "动量法直觉" },
    });
    fireEvent.change(screen.getByLabelText("快速记一条笔记内容"), {
      target: { value: "动量法可以缓解峡谷方向的锯齿震荡。" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));

    await waitFor(() => expect(createdNotes.length).toBe(1));
    expect(createdNotes[0]).toMatchObject({
      scope: "library",
      title: "动量法直觉",
      content: "动量法可以缓解峡谷方向的锯齿震荡。",
      references: [{ document_id: "doc-1", title: "梯度下降讲义" }],
    });
    expect(await screen.findByText("动量法直觉")).toBeTruthy();
  });

  it("opens inline citation preview and Auto-Reveals nested folder from Evidence tab", async () => {
    act(() => {
      useUiStore.setState({ workspaceTab: "evidence" });
    });

    render(
      <MemoryRouter>
        <ContextPanel view={makeView({ wideDesktop: false })} />
      </MemoryRouter>,
    );

    expect(screen.getByText("本轮回答来源")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "同屏对照原文" }));

    expect(await screen.findByLabelText("资料原文同屏预览")).toBeTruthy();
    expect(useUiStore.getState().workspacePreview).toMatchObject({
      kind: "document",
      documentId: "doc-2",
      chunkId: "chunk-2",
    });

    // Single-slot mode shows ← 返回 button that returns to 3-tab list
    fireEvent.click(screen.getByRole("button", { name: "返回" }));
    expect(useUiStore.getState().workspacePreview).toBeNull();
  });

  it("supports folder-level scope focus and external change dirty dot with sync reset", async () => {
    const setScope = vi.fn();
    render(
      <MemoryRouter>
        <ContextPanel view={makeView({ setDocumentScope: setScope })} />
      </MemoryRouter>,
    );

    expect(await screen.findByText("02-线性代数")).toBeTruthy();

    // External change detection lights the dirty indicator on 同步 button
    const syncBtn = await screen.findByRole("button", { name: "同步（检测到 2 份外部变动）" });
    expect(syncBtn.className).toContain("has-updates");
    expect(syncBtn.getAttribute("title")).toContain("检测到 2 份外部文件变动");

    // Folder-level scope focus sets selectedDocumentIds to that folder's indexed docs
    fireEvent.click(screen.getByRole("button", { name: "本轮聚焦目录 02-线性代数" }));
    expect(setScope).toHaveBeenCalledWith(["doc-2"]);

    // Clicking 同步 runs incremental sync and clears the dirty indicator
    fireEvent.click(syncBtn);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "同步资料库文件" }).className).not.toContain("has-updates");
    });
  });
});
