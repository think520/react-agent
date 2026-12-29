import { describe, expect, it } from "vitest";

import { reconcileSessionSnapshot } from "./chatStateLedger";
import { getOrComputeDerived, splitMarkdownBlocks } from "./markdownBlocks";

describe("splitMarkdownBlocks", () => {
  it("keeps fenced code blocks and display math blocks intact across blank lines", () => {
    const md = [
      "第一段正文。",
      "",
      "```python",
      "def f():",
      "",
      "    return 1",
      "```",
      "",
      "$$",
      "a + b = c",
      "",
      "d = e",
      "$$",
      "",
      "收尾段落。",
    ].join("\n");

    const blocks = splitMarkdownBlocks(md);
    expect(blocks).toHaveLength(4);
    expect(blocks[0]).toBe("第一段正文。");
    expect(blocks[1]).toContain("def f():\n\n    return 1");
    expect(blocks[2]).toContain("$$\na + b = c\n\nd = e\n$$");
    expect(blocks[3]).toBe("收尾段落。");
  });

  it("caches derived values per message object in WeakMap", () => {
    const obj = { id: "m1" };
    let calls = 0;
    const first = getOrComputeDerived(obj, "k", () => { calls += 1; return [1, 2]; });
    const second = getOrComputeDerived(obj, "k", () => { calls += 1; return [3, 4]; });
    expect(second).toBe(first);
    expect(calls).toBe(1);
  });
});

describe("reconcileSessionSnapshot entryFence", () => {
  it("drops stale snapshots from a previous session entry fence", () => {
    const current = [{ role: "user" as const, content: "Session B" }];
    const stale = [{ role: "user" as const, content: "Session A" }];
    const result = reconcileSessionSnapshot(current, stale, {
      requestedAt: 100,
      lastLiveWriteAt: 50,
      sending: false,
      entryFence: 1,
      currentFence: 2,
    });
    expect(result).toBe(current);
  });
});
