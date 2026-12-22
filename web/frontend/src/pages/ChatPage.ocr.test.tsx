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

describe("ChatPage explicit DeepSeek OCR confirmation for scanned files and images", () => {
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
      supported_extensions: [".pdf", ".png"],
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
    // Must not upload before user confirms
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

  it("converts an attached image into an OCR text attachment after explicit confirmation", async () => {
    setAttachments([
      {
        type: "image",
        name: "board.png",
        mime_type: "image/png",
        data_url: "data:image/png;base64,iVBORw0KGgo=",
      },
    ]);
    vi.spyOn(api, "ocrStatus").mockResolvedValue({
      available: true,
      provider: "deepseek",
      endpoint_host: "api.deepseek.com",
      reason_code: "ready",
      reason: "ok",
      action: "",
      supported_extensions: [".png"],
      max_file_bytes: 100 * 1024 * 1024,
      max_pages: 1000,
    });
    const ocrSpy = vi.spyOn(api, "ocrChatAttachment").mockResolvedValue({
      attachment: {
        type: "file",
        name: "board.png",
        mime_type: "image/png",
        text: "板书推导：e^{iπ} + 1 = 0",
        char_count: 15,
        truncated: false,
        ocr_method: "deepseek_ocr",
        page_count: 1,
        warnings: [],
      },
    });

    render(<MemoryRouter initialEntries={["/chat"]}><ChatPage /></MemoryRouter>);

    fireEvent.click(screen.getByRole("button", { name: "OCR 识别 board.png" }));
    expect(await screen.findByRole("region", { name: "聊天附件 DeepSeek OCR 确认" })).toBeInTheDocument();
    expect(ocrSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /确认并 OCR 识字/ }));

    await waitFor(() => expect(ocrSpy).toHaveBeenCalledTimes(1));
    expect(useChatUiStore.getState().attachments).toEqual([
      expect.objectContaining({
        type: "file",
        name: "board.png",
        ocr_method: "deepseek_ocr",
        text: "板书推导：e^{iπ} + 1 = 0",
      }),
    ]);
  });

  it("shows honest setup guidance without confirm action when DeepSeek OCR is not configured", async () => {
    setAttachments([
      {
        type: "image",
        name: "formula.png",
        mime_type: "image/png",
        data_url: "data:image/png;base64,iVBORw0KGgo=",
      },
    ]);
    vi.spyOn(api, "ocrStatus").mockResolvedValue({
      available: false,
      provider: "deepseek",
      endpoint_host: "api.deepseek.com",
      reason_code: "ocr_not_configured",
      reason: "尚未配置 DeepSeek API Key，暂不可使用 DeepSeek OCR 云端解析。",
      action: "前往「设置 → AI 与模型」配置 DeepSeek 供应商密钥后再试。",
      supported_extensions: [".png"],
      max_file_bytes: 100 * 1024 * 1024,
      max_pages: 1000,
    });
    const ocrSpy = vi.spyOn(api, "ocrChatAttachment");

    render(<MemoryRouter initialEntries={["/chat"]}><ChatPage /></MemoryRouter>);

    fireEvent.click(screen.getByRole("button", { name: "OCR 识别 formula.png" }));
    expect(await screen.findByText(/尚未配置 DeepSeek API Key/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "去设置 DeepSeek" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /确认并 OCR 识字/ })).not.toBeInTheDocument();
    expect(ocrSpy).not.toHaveBeenCalled();
  });
});
