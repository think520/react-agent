import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import { NotesPage } from "./NotesPage";

/**
 * 笔记草稿。
 *
 * 2026-09-28 审查（`docs/reviews/2026-09-28-remediation-code-review.md` F01）确认四条边界
 * 曾经全是坏的：同一篇笔记重开会被服务端旧正文盖掉、A 的草稿被 B 顶掉（共用一个 key）、
 * 输入后 250ms 内 pagehide 不落盘、清空正文后离开旧正文又回来。
 * 下面 `describe("R02 草稿隔离与恢复")` 就是那四条探针（从
 * `docs/reviews/evidence/2026-09-28/drafts-probe-source.tsx.txt` 转正，按"资料库 + 笔记"的新 key 形状改写）。
 */

const hoisted = vi.hoisted(() => ({ ctx: {} as Record<string, unknown> }));

vi.mock("react-router-dom", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router-dom")>();
  return { ...actual, useOutletContext: () => hoisted.ctx };
});

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      memoryKnowledge: vi.fn(),
      createMemoryKnowledge: vi.fn(),
      updateMemoryKnowledge: vi.fn(),
      deleteMemoryKnowledge: vi.fn(),
      noteImportCapabilities: vi.fn(),
      transcribeNoteFiles: vi.fn(),
      deleteNoteAsset: vi.fn(),
      exportSingleNote: vi.fn(),
      polishNoteFormula: vi.fn(),
    },
  };
});

/** 草稿按"资料库 + 笔记"存；新笔记用 new 这个槽位。 */
const keyFor = (draftId: string) => `bobodan:note-draft:lib-1:${draftId}`;
const originalA = ["# Note A", "", "Saved A"].join("\n");
const editedA = ["# Note A", "", "Unsaved A must survive"].join("\n");
const originalB = ["# Note B", "", "Saved B"].join("\n");

function renderPage() {
  return render(<MemoryRouter><NotesPage /></MemoryRouter>);
}

function seedTwoNotes() {
  vi.mocked(api.memoryKnowledge).mockResolvedValue({ items: [
    { id: "a", title: "Note A", content: "Saved A", revision: 1, scope: "library", pinned: false, references: [], updated_at: "2026-09-28" },
    { id: "b", title: "Note B", content: "Saved B", revision: 1, scope: "library", pinned: false, references: [], updated_at: "2026-09-28" },
  ] } as never);
}

beforeEach(() => {
  localStorage.clear();
  hoisted.ctx = {
    documents: [],
    activeLibrary: { library_id: "lib-1", name: "测试资料库", available: true },
    settings: { preferences: { memory: { enabled: true } } },
  };
  vi.mocked(api.memoryKnowledge).mockResolvedValue({ items: [] });
  vi.mocked(api.createMemoryKnowledge).mockResolvedValue({ item: {} } as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
});

describe("NotesPage drafts", () => {
  it("restores an unsaved draft after leaving the page", async () => {
    const first = renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "写笔记" }));
    fireEvent.change(screen.getByRole("textbox", { name: "笔记正文" }), {
      target: { value: "# 向量检索\n\n这是还没有保存的理解。" },
    });
    first.unmount();

    renderPage();

    await waitFor(() => expect(screen.getByRole("textbox", { name: "笔记正文" }))
      .toHaveValue("# 向量检索\n\n这是还没有保存的理解。"));
  });

  it("clears the local draft after a successful save", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "写笔记" }));
    fireEvent.change(screen.getByRole("textbox", { name: "笔记正文" }), {
      target: { value: "# 标题\n\n正文" },
    });
    // 先确认草稿**真的落过盘**，否则"保存后为空"这条断言会假通过。
    await waitFor(() => expect(localStorage.getItem(keyFor("new"))).toContain("正文"));
    fireEvent.click(screen.getByRole("button", { name: "保存笔记" }));

    await waitFor(() => expect(api.createMemoryKnowledge).toHaveBeenCalled());
    await waitFor(() => expect(localStorage.getItem(keyFor("new"))).toBeNull());
  });

  it("shows the 20000 character limit before the backend can reject the note", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "写笔记" }));
    fireEvent.change(screen.getByRole("textbox", { name: "笔记正文" }), {
      target: { value: "# 标题\n\n" + "字".repeat(20001) },
    });

    expect(screen.getByText(/20001\/20000/)).toHaveClass("over-limit");
    expect(screen.getByRole("button", { name: "保存笔记" })).toBeDisabled();
    expect(api.createMemoryKnowledge).not.toHaveBeenCalled();
  });
});

describe("R02 草稿隔离与恢复（F01）", () => {
  it("重开同一篇笔记，恢复的是没保存的那次修改", async () => {
    seedTwoNotes();
    renderPage();
    const edit = (await screen.findAllByRole("button", { name: "编辑" }))[0];
    fireEvent.click(edit);
    expect(screen.getByRole("textbox", { name: "笔记正文" })).toHaveValue(originalA);

    fireEvent.change(screen.getByRole("textbox", { name: "笔记正文" }), { target: { value: editedA } });
    fireEvent.keyDown(screen.getByRole("textbox", { name: "笔记正文" }), { key: "Escape" });
    expect(JSON.parse(localStorage.getItem(keyFor("a"))!).markdown).toBe(editedA);

    fireEvent.click(edit);
    expect(screen.getByRole("textbox", { name: "笔记正文" })).toHaveValue(editedA);
  });

  it("编辑另一篇笔记不会顶掉上一篇的草稿", async () => {
    seedTwoNotes();
    const page = renderPage();
    const edit = await screen.findAllByRole("button", { name: "编辑" });
    fireEvent.click(edit[0]);
    fireEvent.change(screen.getByRole("textbox", { name: "笔记正文" }), { target: { value: editedA } });
    fireEvent.keyDown(screen.getByRole("textbox", { name: "笔记正文" }), { key: "Escape" });

    fireEvent.click(edit[1]);
    expect(screen.getByRole("textbox", { name: "笔记正文" })).toHaveValue(originalB);
    fireEvent.keyDown(screen.getByRole("textbox", { name: "笔记正文" }), { key: "Escape" });

    page.unmount();
    renderPage();
    await screen.findAllByRole("button", { name: "编辑" });
    fireEvent.click(screen.getAllByRole("button", { name: "编辑" })[0]);
    expect(screen.getByRole("textbox", { name: "笔记正文" })).toHaveValue(editedA);
  });

  it("防抖窗口内触发 pagehide 也要落盘", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "写笔记" }));
    fireEvent.change(screen.getByRole("textbox", { name: "笔记正文" }), { target: { value: editedA } });
    fireEvent(window, new Event("pagehide"));
    expect(localStorage.getItem(keyFor("new"))).not.toBeNull();
  });

  it("清空正文之后不该把旧正文找回来", async () => {
    const page = renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "写笔记" }));
    fireEvent.change(screen.getByRole("textbox", { name: "笔记正文" }), { target: { value: editedA } });
    await waitFor(() => expect(localStorage.getItem(keyFor("new"))).toContain("Unsaved A must survive"));

    fireEvent.change(screen.getByRole("textbox", { name: "笔记正文" }), { target: { value: "" } });
    page.unmount();
    renderPage();
    expect(localStorage.getItem(keyFor("new"))).toBeNull();
    expect(screen.queryByRole("textbox", { name: "笔记正文" })).toBeNull();
  });
});

describe("Wave B2 笔记导入、手写 OCR 校对与分栏预览", () => {
  it("导入本地 Markdown 文件后自动进入分栏实时 KaTeX 预览", async () => {
    renderPage();
    await screen.findByRole("button", { name: "导入笔记" });
    const fileInput = screen.getByLabelText("选择要导入的笔记文件") as HTMLInputElement;
    const mdFile = new File(["# 贝叶斯公式\n\n后验概率 $P(A|B) = \\frac{P(B|A)P(A)}{P(B)}$。"], "bayes.md", {
      type: "text/markdown",
    });
    Object.defineProperty(mdFile, "text", {
      value: async () => "# 贝叶斯公式\n\n后验概率 $P(A|B) = \\frac{P(B|A)P(A)}{P(B)}$。",
    });

    fireEvent.change(fileInput, { target: { files: [mdFile] } });

    await waitFor(() => expect(screen.getByRole("textbox", { name: "笔记正文" })).toHaveValue(
      "# 贝叶斯公式\n\n后验概率 $P(A|B) = \\frac{P(B|A)P(A)}{P(B)}$。",
    ));
    expect(screen.getByLabelText("笔记实时预览")).toBeInTheDocument();
  });

  it("导入多张手写照片展示拍摄贴士、顺序调整与视觉防脑补转录，支持 [模糊] 跳转高亮和看图复核公式", async () => {
    vi.mocked(api.noteImportCapabilities).mockResolvedValue({
      vision_available: true,
      vision_models: [
        { ref: "openai::gpt-4o", provider: "openai", model: "gpt-4o", label: "openai · GPT-4o", is_default: true },
      ],
      recommended_image_engine: "vision",
      recommended_pdf_engine: "deepseek_ocr",
      max_images: 6,
      max_content_length: 20000,
      low_res_threshold: 800,
      ocr: {
        available: true,
        endpoint_host: "api.deepseek.com",
        provider: "deepseek",
        reason: "",
        reason_code: "ready",
        action: "",
        supported_extensions: [".pdf", ".png", ".jpg"],
        max_file_bytes: 104857600,
        max_pages: 1000,
      },
    });
    vi.mocked(api.transcribeNoteFiles).mockResolvedValue({
      ok: true,
      title: "拉格朗日中值定理",
      markdown: "# 拉格朗日中值定理\n\n上半页：f(b) - f(a) = [模糊](b - a)\n\n下半页：推论应用",
      engine_used: "vision",
      model_label: "openai · GPT-4o",
      fallback_reason: "",
      assets: [
        { asset_id: "aaaaaaaaaaaaaaaa", filename: "top.jpg", scope: "library", mime_type: "image/jpeg", width: 1200, height: 900 },
        { asset_id: "bbbbbbbbbbbbbbbb", filename: "bottom.jpg", scope: "library", mime_type: "image/jpeg", width: 1200, height: 900 },
      ],
      quality: {
        level: "review",
        unclear_count: 1,
        summary: "已标出 1 处 [模糊]，建议点击跳转并对照原图确认后再保存。",
        warnings: [],
      },
    });
    vi.mocked(api.polishNoteFormula).mockResolvedValue({
      ok: true,
      markdown: "# 拉格朗日中值定理\n\n上半页：$f(b) - f(a) = f'(\\xi)(b - a)$\n\n下半页：推论应用",
      used_vision: true,
      model_label: "openai · GPT-4o",
      mode_note: "已结合原始手写照片完成看图校对与公式排版。",
    });
    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:handwriting-preview");
    URL.revokeObjectURL = vi.fn();

    try {
      renderPage();
      await screen.findByRole("button", { name: "导入笔记" });
      const fileInput = screen.getByLabelText("选择要导入的笔记文件") as HTMLInputElement;
      const topFile = new File(["fake-top"], "top.jpg", { type: "image/jpeg" });
      const bottomFile = new File(["fake-bottom"], "bottom.jpg", { type: "image/jpeg" });

      fireEvent.change(fileInput, { target: { files: [topFile, bottomFile] } });

      // Must NOT upload before explicit user confirmation; shooting tips & queue appear
      expect(await screen.findByRole("region", { name: "手写笔记识别确认" })).toBeInTheDocument();
      expect(screen.getByRole("list", { name: "提高手写识别准确率的拍摄建议" })).toBeInTheDocument();
      expect(api.transcribeNoteFiles).not.toHaveBeenCalled();

      fireEvent.click(await screen.findByRole("button", { name: "确认并开始防脑补转录" }));

      await waitFor(() => expect(api.transcribeNoteFiles).toHaveBeenCalledWith(
        [topFile, bottomFile],
        expect.objectContaining({
          engine: "vision",
          provider: "openai::gpt-4o",
          scope: "library",
          confirmed: true,
        }),
      ));

      // Quality banner & highlighted [模糊] mark & persisted handwriting gallery appear
      expect(await screen.findByRole("status", { name: "识别质量校对提示" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /跳到下一处 \[模糊\]（1）/ })).toBeInTheDocument();
      expect(await screen.findByAltText("手写原图：top.jpg")).toBeInTheDocument();
      expect(screen.getByRole("tab", { name: /第 2 张 · bottom.jpg/ })).toBeInTheDocument();
      await waitFor(() => expect(document.querySelector(".note-unclear-mark")).not.toBeNull());

      // Visual-assisted formula polish sends persisted asset_ids
      fireEvent.click(screen.getByRole("button", { name: "AI 看图复核公式" }));
      await waitFor(() => expect(api.polishNoteFormula).toHaveBeenCalledWith(
        expect.stringContaining("[模糊]"),
        expect.objectContaining({
          asset_ids: ["aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb"],
          scope: "library",
        }),
      ));
      await waitFor(() => expect(screen.getByRole("textbox", { name: "笔记正文" }))
        .toHaveValue("# 拉格朗日中值定理\n\n上半页：$f(b) - f(a) = f'(\\xi)(b - a)$\n\n下半页：推论应用"));

      // Undo polish restores original transcription
      fireEvent.click(screen.getByRole("button", { name: "撤回排版" }));
      expect(screen.getByRole("textbox", { name: "笔记正文" }))
        .toHaveValue("# 拉格朗日中值定理\n\n上半页：f(b) - f(a) = [模糊](b - a)\n\n下半页：推论应用");
    } finally {
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
    }
  });

  it("阅读视图展示持久化的手写原图，并支持单篇导出 .md", async () => {
    vi.mocked(api.memoryKnowledge).mockResolvedValue({ items: [
      {
        id: "n-hw",
        title: "手写推导笔记",
        content: "推导过程完整。",
        revision: 1,
        scope: "library",
        pinned: false,
        references: [],
        assets: [{ asset_id: "cccccccccccccccc", filename: "page1.png", scope: "library", mime_type: "image/png" }],
        updated_at: "2026-12-25",
      },
    ] } as never);
    vi.mocked(api.exportSingleNote).mockResolvedValue({
      filename: "手写推导笔记.md",
      content: "# 手写推导笔记\n\n推导过程完整。\n",
    });
    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:export-md");
    URL.revokeObjectURL = vi.fn();
    try {
      renderPage();
      expect(await screen.findByText("含 1 张原图")).toBeInTheDocument();
      fireEvent.click(screen.getByText("手写推导笔记"));
      expect(await screen.findByRole("region", { name: "关联手写原图" })).toBeInTheDocument();
      expect(screen.getByAltText("关联手写原图：page1.png")).toBeInTheDocument();

      fireEvent.click(screen.getAllByRole("button", { name: "导出 .md" })[0]);
      await waitFor(() => expect(api.exportSingleNote).toHaveBeenCalledWith("n-hw"));
    } finally {
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
    }
  });

  it("点击笔记卡片直接打开渲染阅读视图，且支持 Ctrl+\\ 切换分栏", async () => {
    seedTwoNotes();
    renderPage();
    fireEvent.click(await screen.findByText("Note A"));

    expect(await screen.findByRole("article", { name: "笔记阅读视图" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "出巩固题" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "编辑笔记" }));
    const box = screen.getByRole("textbox", { name: "笔记正文" });
    expect(screen.queryByLabelText("笔记实时预览")).toBeNull();
    fireEvent.keyDown(box, { key: "\\", ctrlKey: true });
    expect(screen.getByLabelText("笔记实时预览")).toBeInTheDocument();
  });
});
