import { cleanup, render } from "@testing-library/react";
import ReactMarkdown from "react-markdown";
import { afterEach, describe, expect, it } from "vitest";

import {
  MARKDOWN_REHYPE_PLUGINS,
  MARKDOWN_REMARK_PLUGINS,
  decodeHtmlEntities,
  hasMathMarkup,
  normalizeMathDelimiters,
} from "./markdownMath";

afterEach(cleanup);

describe("markdownMath", () => {
  it("normalizes DeepSeek OCR \\(...\\) and \\[...\\] delimiters while preserving code blocks", () => {
    const input = [
      "损失函数 \\( L(\\theta) \\) 的梯度更新公式：",
      "\\[",
      "\\theta_{t+1} = \\theta_t - \\eta \\nabla L(\\theta_t)",
      "\\]",
      "代码里保持原样：`\\(not_math\\)`",
      "```bash",
      "echo '\\[keep_literal\\]'",
      "```",
    ].join("\n");

    const normalized = normalizeMathDelimiters(input);
    expect(normalized).toContain("$L(\\theta)$");
    expect(normalized).toContain("$$\n\\theta_{t+1} = \\theta_t - \\eta \\nabla L(\\theta_t)\n$$");
    expect(normalized).toContain("`\\(not_math\\)`");
    expect(normalized).toContain("echo '\\[keep_literal\\]'");
  });

  it("renders inline formulas, display fractions, and implication arrows with KaTeX", () => {
    const content = normalizeMathDelimiters(
      "若 $0 < \\xi < x$，则 \\(\\frac{x}{1+x} < \\ln(1+x) < x\\) 且 $A \\Rightarrow B \\iff C$。",
    );
    const { container } = render(
      <ReactMarkdown
        remarkPlugins={MARKDOWN_REMARK_PLUGINS}
        rehypePlugins={MARKDOWN_REHYPE_PLUGINS}
      >
        {content}
      </ReactMarkdown>,
    );

    const katexNodes = container.querySelectorAll(".katex");
    expect(katexNodes.length).toBeGreaterThanOrEqual(3);
    const visibleHtmlText = Array.from(container.querySelectorAll(".katex-html"))
      .map((node) => node.textContent || "")
      .join(" ");
    expect(visibleHtmlText).toContain("ξ");
    expect(visibleHtmlText).toContain("⇒");
    expect(visibleHtmlText).not.toContain("\\frac");
    expect(visibleHtmlText).not.toContain("\\Rightarrow");
  });

  it("detects math markup cleanly without false positives on plain Chinese text", () => {
    expect(hasMathMarkup("求极限 $\\lim_{x \\to 0} \\frac{\\sin x}{x}$")).toBe(true);
    expect(hasMathMarkup("公式 \\(E = mc^2\\)")).toBe(true);
    expect(hasMathMarkup("普通中文题目，没有公式。")).toBe(false);
  });

  it("Wave A7: promotes standalone single-line $$...$$ to display math so \\tag{*} renders without ParseError", () => {
    const raw = "由中值定理可得：\n$$\\ln(1+x)=\\frac{x}{1+\\xi}.\\tag{*}$$\n证毕。";
    const normalized = normalizeMathDelimiters(raw);
    const { container } = render(
      <ReactMarkdown
        remarkPlugins={MARKDOWN_REMARK_PLUGINS}
        rehypePlugins={MARKDOWN_REHYPE_PLUGINS}
      >
        {normalized}
      </ReactMarkdown>,
    );
    expect(container.querySelector(".katex-display")).not.toBeNull();
    expect(container.querySelector(".katex-error")).toBeNull();
    expect(decodeHtmlEntities("0 &lt; \\xi &lt; x &amp; y")).toBe("0 < \\xi < x & y");
  });
});
