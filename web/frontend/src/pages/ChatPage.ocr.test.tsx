import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "../lib/api";
import { setAttachments, useChatUiStore } from "../stores/chatStore";
import { useHandoffStore } from "../stores/handoffStore";
import { ChatPage } from "./ChatPage";

const hoisted = vi.hoisted(() => ({
  ctx: {} as Record<string, unknown>,
}));

vi.mock("react-router-dom", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router-dom")>();
  return { ...actual, useOutletContext: () => hoisted.ctx };
});

function shellContext() {
  return {
    refreshSessions: vi.fn().mockResolvedValue(undefined),
    refreshSettings: vi.fn().mockResolvedValue(null),
    sessions: [],
    settings: {
      default_provider: "deepseek",
      providers: [{ name: "deepseek", configured: true, model: "deepseek-chat" }],
      skills: [],
      preferences: {
        revision: 0,
        assistant: { display_name: "Bobodan", answer_depth: "standard" },
        memory: { enabled: true },
      },
    },
    documents: [],
    selectedDocumentIds: [],
    selectedDocuments: [],
    openContext: vi.fn(),
    openConceptDetail: vi.fn(),
    showKnowledgeContext: vi.fn(),
    receiveKnowledgeContext: vi.fn(),
    clearKnowledgeContext: vi.fn(),
    showSourceContext: vi.fn(),
    clearDocumentScope: vi.fn(),
    activeLibrary: { library_id: "lib-1", name: "Study" },
    openLibrarySetup: vi.fn(),
    startDocumentImport: vi.fn(),
    documentImporting: false,
    libraryReady: true,
  };
}

beforeEach(() => {
  localStorage.clear();
  useHandoffStore.setState({ chatDraft: null });
  setAttachments([]);
  hoisted.ctx = shellContext();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  setAttachments([]);
  localStorage.clear();
});

describe("ChatPage scanned-document OCR confirmation and native multimodal images", () => {
  it("opens explicit OCR confirmation when an uploaded PDF has no extractable text, then attaches OCR result on confirm", async () => {
    vi.spyOn(api, "extractChatAttachment").mockRejectedValue(
      new ApiError("无法从「scanned.pdf」提取正文：可能是扫描件。", "attachment_extract_empty", 422),
    );
    const statusSpy = vi.spyOn(api, "ocrStatus").mockResolvedValue({
      available: true,
      provider: "deepseek",
      endpoint_host: "api.deepseek.com",
      reason_code: "ready",
      reason: "已检测到 DeepSeek API Key。",
      action: "",
      supported_extensions: [".pdf", ".pptx"],
      max_file_bytes: 100 * 1024 * 1024,
      max_pages: 1000,
    });
    const ocrSpy = vi.spyOn(api, "ocrChatAttachment").mockResolvedValue({
      attachment: {
        type: "file",
        name: "scanned.pdf",
        mime_type: "application/pdf",
        text: "第 1 页：拉格朗日中值定理。",
        char_count: 14,
        truncated: false,
        ocr_method: "deepseek_ocr",
        page_count: 1,
        warnings: [],
      },
    });

    const { container } = render(<MemoryRouter initialEntries={["/chat"]}><ChatPage /></MemoryRouter>);
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const pdfFile = new File([new Uint8Array([37, 80, 68, 70])], "scanned.pdf", { type: "application/pdf" });

    fireEvent.change(input, { target: { files: [pdfFile] } });

    expect(await screen.findByRole("region", { name: "聊天附件 DeepSeek OCR 确认" })).toBeInTheDocument();
    await waitFor(() => expect(statusSpy).toHaveBeenCalledTimes(1));
    expect(ocrSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /确认并 OCR 识字/ }));

    await waitFor(() =>
      expect(ocrSpy).toHaveBeenCalledWith(pdfFile, {
        confirmed: true,
        purpose: "rich_layout_recognition",
      }),
    );
    expect(await screen.findByText("scanned.pdf")).toBeInTheDocument();
    expect(screen.getByText("OCR")).toBeInTheDocument();
    expect(useChatUiStore.getState().attachments).toEqual([
      expect.objectContaining({ type: "file", name: "scanned.pdf", ocr_method: "deepseek_ocr" }),
    ]);
  });

  it("keeps pasted/attached images as native multimodal attachments without an OCR detour button", () => {
    setAttachments([
      {
        type: "image",
        name: "board.png",
        mime_type: "image/png",
        data_url: "data:image/png;base64,iVBORw0KGgo=",
      },
    ]);

    render(<MemoryRouter initialEntries={["/chat"]}><ChatPage /></MemoryRouter>);

    expect(screen.getByAltText("board.png")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /OCR/ })).not.toBeInTheDocument();
  });

  it("shows honest setup guidance without confirm action when DeepSeek OCR is not configured", async () => {
    vi.spyOn(api, "extractChatAttachment").mockRejectedValue(
      new ApiError("无法从「slides.pptx」提取正文。", "attachment_extract_empty", 422),
    );
    vi.spyOn(api, "ocrStatus").mockResolvedValue({
      available: false,
      provider: "deepseek",
      endpoint_host: "api.deepseek.com",
      reason_code: "ocr_not_configured",
      reason: "尚未配置 DeepSeek API Key，暂不可使用 DeepSeek OCR 云端解析。",
      action: "前往「设置 → AI 与模型」配置 DeepSeek 供应商密钥后再试。",
      supported_extensions: [".pdf", ".pptx"],
      max_file_bytes: 100 * 1024 * 1024,
      max_pages: 1000,
    });
    const ocrSpy = vi.spyOn(api, "ocrChatAttachment");

    const { container } = render(<MemoryRouter initialEntries={["/chat"]}><ChatPage /></MemoryRouter>);
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const pptxFile = new File([new Uint8Array([80, 75, 3, 4])], "slides.pptx", {
      type: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    });

    fireEvent.change(input, { target: { files: [pptxFile] } });
    expect(await screen.findByText(/尚未配置 DeepSeek API Key/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "去设置 DeepSeek" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /确认并 OCR 识字/ })).not.toBeInTheDocument();
    expect(ocrSpy).not.toHaveBeenCalled();
  });

  it("Wave A2: shows inline guardrail banner with 1-click vision switch and explicit OCR detour when model supports_vision is false", async () => {
    hoisted.ctx = {
      ...shellContext(),
      settings: {
        default_provider: "deepseek",
        providers: [
          {
            name: "deepseek",
            configured: true,
            model: "deepseek-chat",
            supports_vision: false,
            models: [{ id: "deepseek-chat", name: "DeepSeek Chat", supports_vision: false }],
          },
          {
            name: "openai",
            configured: true,
            model: "gpt-4o-mini",
            supports_vision: true,
            models: [{ id: "gpt-4o-mini", name: "GPT-4o mini", supports_vision: true }],
          },
        ],
        skills: [],
        preferences: {
          revision: 0,
          assistant: { display_name: "Bobodan", answer_depth: "standard" },
          memory: { enabled: true },
        },
      },
    };
    setAttachments([
      {
        type: "image",
        name: "problem.png",
        mime_type: "image/png",
        data_url: "data:image/png;base64,iVBORw0KGgo=",
      },
    ]);

    render(<MemoryRouter initialEntries={["/chat"]}><ChatPage /></MemoryRouter>);

    expect(screen.getByText(/不支持直接看图/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /切换到 GPT-4o mini/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /OCR 识字后提问/ })).toBeInTheDocument();
  });
});
