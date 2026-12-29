import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Outlet, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentReader, computeReaderRailTop } from "./DocumentReader";
import { api } from "../lib/api";
import type { DocumentSummary } from "../types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderReader(doc: DocumentSummary, onSectionsLoaded = vi.fn()) {
  const outletContext = {
    selectedDocumentIds: [],
    toggleDocumentScope: vi.fn(),
  };

  function ShellStub() {
    return <Outlet context={outletContext} />;
  }

  return render(
    <MemoryRouter initialEntries={["/library"]}>
      <Routes>
        <Route element={<ShellStub />}>
          <Route
            path="*"
            element={
              <DocumentReader
                documentId={doc.document_id}
                collection="material"
                documentSummary={doc}
                onSectionsLoaded={onSectionsLoaded}
              />
            }
          />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

const scannedPdfDoc: DocumentSummary = {
  document_id: "doc-scan-1",
  source: "course/scanned_notes.pdf",
  kind: "course_document",
  title: "扫描版概率论讲义",
  collection: "material",
  content_role: "content",
  has_original: true,
  ocr_supported: true,
  extraction_status: "empty",
  extraction_total_units: 12,
  extraction_extracted_units: 0,
  extraction_empty_units: 12,
  chunk_count: 0,
};

describe("DocumentReader capability-aware DeepSeek OCR confirmation flow", () => {
  beforeEach(() => {
    vi.spyOn(api, "document").mockResolvedValue({
      document: scannedPdfDoc,
      sections: [],
    });
    vi.spyOn(api, "documentAnchors").mockResolvedValue({ anchors: [], count: 0 });
    vi.spyOn(api, "knowledgeByDocument").mockResolvedValue({ items: [] });
  });

  it("computeReaderRailTop clears sticky .reader-topbar and .reader-tabs inside scroller", () => {
    const scroller = document.createElement("div");
    scroller.getBoundingClientRect = () => ({ top: 128, bottom: 800, left: 0, right: 1200, width: 1200, height: 672, x: 0, y: 128, toJSON: () => ({}) });

    const tabs = document.createElement("div");
    tabs.className = "reader-tabs";
    tabs.getBoundingClientRect = () => ({ top: 128, bottom: 172, left: 0, right: 1200, width: 1200, height: 44, x: 0, y: 128, toJSON: () => ({}) });
    scroller.appendChild(tabs);

    expect(computeReaderRailTop(scroller)).toBe(184);
    expect(computeReaderRailTop(null)).toBe(88);
  });

  it("opens explicit confirmation card before calling OCR and renders extracted sections after confirm", async () => {
    const ocrStatusSpy = vi.spyOn(api, "ocrStatus").mockResolvedValue({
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
    const runOcrSpy = vi.spyOn(api, "runDocumentOcr").mockResolvedValue({
      document: {
        ...scannedPdfDoc,
        extraction_status: "complete",
        extraction_parser: "deepseek_ocr",
        extraction_extracted_units: 12,
        extraction_empty_units: 0,
        chunk_count: 2,
      },
      sections: [
        {
          chunk_id: "ocr-c1",
          heading: "贝叶斯定理",
          page_start: 1,
          text: "后验概率与先验概率和似然函数成正比。",
        },
      ],
      extraction: {
        status: "complete",
        parser: "deepseek_ocr",
        total_units: 12,
        extracted_units: 12,
        empty_units: 0,
        extracted_characters: 20,
        image_count: 0,
        warnings: ["ocr_page_truncated"],
      },
      ocr: {
        id: "ocr-1",
        provider: "deepseek",
        purpose: "rich_layout_recognition",
        page_count: 12,
        chunk_count: 1,
        usage: { input_tokens: 100, output_tokens: 120 },
        warnings: ["ocr_page_truncated"],
      },
    });
    const onSectionsLoaded = vi.fn();

    renderReader(scannedPdfDoc, onSectionsLoaded);

    const trigger = await screen.findByRole("button", { name: /DeepSeek OCR 识别/ });
    fireEvent.click(trigger);

    await waitFor(() => expect(ocrStatusSpy).toHaveBeenCalledTimes(1));
    // Never uploads before the user explicitly confirms
    expect(runOcrSpy).not.toHaveBeenCalled();
    expect(screen.getByRole("region", { name: "DeepSeek OCR 识别确认" })).toBeInTheDocument();
    expect(screen.getByText(/api\.deepseek\.com/)).toBeInTheDocument();
    expect(screen.getByText(/共 12 页/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /确认并开始识别/ }));

    await waitFor(() =>
      expect(runOcrSpy).toHaveBeenCalledWith("doc-scan-1", {
        confirmed: true,
        purpose: "rich_layout_recognition",
      }),
    );
    expect(await screen.findByText(/后验概率与先验概率和似然函数成正比/)).toBeInTheDocument();
    expect(screen.getByText(/部分页面内容较长已截断/)).toBeInTheDocument();
    expect(onSectionsLoaded).toHaveBeenLastCalledWith([
      expect.objectContaining({ chunk_id: "ocr-c1" }),
    ]);
  });

  it("shows honest setup guidance without confirm button when DeepSeek API key is missing", async () => {
    vi.spyOn(api, "ocrStatus").mockResolvedValue({
      available: false,
      provider: "deepseek",
      endpoint_host: "api.deepseek.com",
      reason_code: "ocr_not_configured",
      reason: "尚未配置 DeepSeek API Key，暂不可使用 DeepSeek OCR 云端解析。",
      action: "前往「设置 → AI 与模型」配置 DeepSeek 供应商密钥后再试。",
      supported_extensions: [".pdf"],
      max_file_bytes: 100 * 1024 * 1024,
      max_pages: 1000,
    });
    const runOcrSpy = vi.spyOn(api, "runDocumentOcr");

    renderReader(scannedPdfDoc);
    fireEvent.click(await screen.findByRole("button", { name: /DeepSeek OCR 识别/ }));

    expect(await screen.findByText(/尚未配置 DeepSeek API Key/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "去设置 DeepSeek" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /确认并开始识别/ })).not.toBeInTheDocument();
    expect(runOcrSpy).not.toHaveBeenCalled();
  });

  it("does not clutter complete documents with an OCR button", async () => {
    const completeDoc: DocumentSummary = {
      ...scannedPdfDoc,
      document_id: "doc-ok-1",
      extraction_status: "complete",
      extraction_empty_units: 0,
      chunk_count: 5,
    };
    vi.spyOn(api, "document").mockResolvedValue({
      document: completeDoc,
      sections: [{ chunk_id: "c1", heading: "概述", page_start: 1, text: "正常文本" }],
    });

    renderReader(completeDoc);
    await waitFor(() => expect(api.document).toHaveBeenCalledWith("doc-ok-1"));
    expect(screen.queryByRole("button", { name: /DeepSeek OCR 识别/ })).not.toBeInTheDocument();
  });
});
