import { describe, expect, it } from "vitest";

import { extractCleanRangeText } from "./useTextSelection";

describe("extractCleanRangeText", () => {
  it("strips hidden .katex-mathml nodes to avoid duplicate formula text", () => {
    const root = document.createElement("div");
    root.innerHTML = '能量公式 <span class="katex"><span class="katex-mathml">E=mc2</span><span class="katex-html">E=mc²</span></span> 成立';
    document.body.appendChild(root);

    const range = document.createRange();
    range.selectNodeContents(root);
    const cleaned = extractCleanRangeText(range);

    expect(cleaned).toContain("E=mc²");
    expect(cleaned).not.toContain("E=mc2");
    root.remove();
  });
});
