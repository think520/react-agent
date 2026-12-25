import { describe, expect, it } from "vitest";

import { PROCESS_FOLD_THRESHOLD, foldProcess } from "./processFold";

const steps = (n: number) => Array.from({ length: n }, (_, i) => ({ phase: "running", message: "步骤" + (i + 1) }));

describe("foldProcess", () => {
  it("does not fold below the threshold", () => {
    const result = foldProcess(steps(2));
    expect(result.folded).toBe(false);
    expect(result.summary).toBe("步骤1 · 步骤2");
  });

  it("folds at or above the threshold", () => {
    const result = foldProcess(steps(PROCESS_FOLD_THRESHOLD));
    expect(result.folded).toBe(true);
    expect(result.summary).toContain("共 3 个步骤");
  });

  it("treats undefined as empty", () => {
    const result = foldProcess(undefined);
    expect(result.folded).toBe(false);
    expect(result.steps).toEqual([]);
  });

  it("Wave A7: settled folded summary does not stay stuck on '正在处理'", () => {
    const result = foldProcess([
      { phase: "completed", message: "正在处理" },
      { phase: "completed", message: "已找到相关本地资料" },
      { phase: "completed", message: "知识地图关系已准备好" },
    ]);
    expect(result.folded).toBe(true);
    expect(result.summary).not.toContain("正在处理");
    expect(result.summary).toContain("知识地图关系已准备好");
  });
});
