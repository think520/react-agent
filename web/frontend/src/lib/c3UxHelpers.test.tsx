import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { practiceApi } from "./api/endpoints/practice";

import { MathText } from "../components/MathText";
import { cleanSourceTitle } from "../components/common";
import { folderDisplayName } from "../components/LibraryTree";
import { highlightQuote } from "./domHighlight";
import { formatBankAnswer, materialLabel } from "../pages/bank/bankMeta";

describe("Wave C3 UX helpers", () => {
  it("renders inline backtick code in MathText even without math markup", () => {
    const { container } = render(<MathText text="更新 `dist[v]` 数组的值" />);
    const code = container.querySelector("code");
    expect(code).not.toBeNull();
    expect(code?.textContent).toBe("dist[v]");
  });

  it("localizes boolean bank answers and strips internal source prefixes", () => {
    expect(formatBankAnswer("true")).toBe("正确");
    expect(formatBankAnswer("FALSE")).toBe("错误");
    expect(formatBankAnswer("")).toBe("（空）");
    expect(materialLabel("本地扩展 · course/inbox/图论讲义.pdf")).toBe("图论讲义");
    expect(cleanSourceTitle("raw/inbox/操作系统.md")).toBe("操作系统.md");
  });

  it("displays raw/inbox and course/inbox folders as 收件箱", () => {
    expect(folderDisplayName({
      type: "folder",
      name: "inbox",
      path: "raw/inbox",
      material_count: 0,
      indexed_count: 0,
      ignored_count: 0,
      ignored_here: [],
      children: [],
      files: [],
    })).toBe("收件箱");
  });

  it("skips .katex-mathml nodes when highlighting quotes", () => {
    const container = document.createElement("div");
    container.innerHTML = `<p>公式 <span class="katex"><span class="katex-mathml">x</span><span class="katex-html">x</span></span> 成立</p>`;
    const ok = highlightQuote(container, "公式 x 成立");
    expect(ok).toBe(true);
    expect(container.querySelector("mark.reader-anchor-mark")).not.toBeNull();
    expect(container.querySelector(".katex-mathml mark")).toBeNull();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("parses PlainTextResponse Markdown and Content-Disposition in exportStudyGuide", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("# 考前复习手册\n\n- Dijkstra", {
      status: 200,
      headers: {
        "Content-Type": "text/markdown; charset=utf-8",
        "Content-Disposition": "attachment; filename*=UTF-8''exam-guide.md",
      },
    }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await practiceApi.exportStudyGuide("算法导论");
    expect(result.markdown).toContain("# 考前复习手册");
    expect(result.filename).toBe("exam-guide.md");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/learning/study-guide/export?course=%E7%AE%97%E6%B3%95%E5%AF%BC%E8%AE%BA",
      expect.any(Object),
    );
  });
});
