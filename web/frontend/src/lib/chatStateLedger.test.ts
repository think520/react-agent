import { describe, expect, it } from "vitest";

import { makeClientId, reconcileSessionSnapshot, rowKeyOf } from "./chatStateLedger";
import { splitErrorDisplay } from "./errorHints";

describe("chatStateLedger (Alma PM-011 / PM-155 / PM-364)", () => {
  it("uses stable SendKey (client_id -> id -> fallback) for message row identity", () => {
    const cid = makeClientId("user");
    expect(rowKeyOf({ client_id: cid, role: "user", content: "hi" }, 0)).toBe(cid);
    expect(rowKeyOf({ id: "srv-1", role: "assistant", content: "hello" }, 1)).toBe("srv-1");
    expect(rowKeyOf({ role: "user", content: "legacy" }, 3)).toBe("user-3");
  });

  it("blocks stale snapshot from erasing live pending messages during streaming", () => {
    const live = [
      { client_id: "u1", role: "user" as const, content: "推导中值定理" },
      { client_id: "a1", role: "assistant" as const, content: "正在推导…", pending: true },
    ];
    const staleSnapshot = [{ role: "user" as const, content: "旧消息" }];
    const result = reconcileSessionSnapshot(live, staleSnapshot, {
      requestedAt: 1000,
      lastLiveWriteAt: 2000,
      sending: true,
    });
    expect(result).toBe(live);
  });

  it("preserves client_id when authoritative server snapshot replaces optimistic messages", () => {
    const current = [
      { client_id: "u1", role: "user" as const, content: "什么是特征值？" },
      { client_id: "a1", role: "assistant" as const, content: "特征值是满足 Ax=λx 的标量", pending: true },
    ];
    const persisted = [
      { role: "user" as const, content: "什么是特征值？" },
      { role: "assistant" as const, content: "特征值是满足 Ax=λx 的标量。" },
    ];
    const merged = reconcileSessionSnapshot(current, persisted, {
      requestedAt: 3000,
      lastLiveWriteAt: 2000,
      sending: false,
    });
    expect(merged).toHaveLength(2);
    expect(merged[0].client_id).toBe("u1");
    expect(merged[1].client_id).toBe("a1");
    expect(merged[1].pending).toBeUndefined();
  });
});

describe("splitErrorDisplay (Alma uxSplitError)", () => {
  it("keeps concise single-line errors without collapsible detail", () => {
    expect(splitErrorDisplay("网络超时，请稍后重试。")).toEqual({
      summary: "网络超时，请稍后重试。",
      detail: null,
    });
  });

  it("splits JSON-embedded or verbose multiline upstream errors into summary + detail", () => {
    const raw = 'deepseek API error: 400 - {"error":{"message":"invalid parameter","type":"bad_request"}}';
    const split = splitErrorDisplay(raw);
    expect(split.summary).toBe("deepseek API error: 400");
    expect(split.detail).toBe(raw);
  });
});
