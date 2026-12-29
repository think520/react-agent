import { afterEach, describe, expect, it, vi } from "vitest";

import { getDueReviewCount, sendDesktopReviewReminder, shouldSendReviewReminder, type BobodanDesktopBridge } from "./useReviewReminder";

describe("useReviewReminder helpers", () => {
  afterEach(() => {
    delete (window as { bobodanDesktop?: BobodanDesktopBridge }).bobodanDesktop;
  });

  it("counts due items from review queue", () => {
    expect(getDueReviewCount(null)).toBe(0);
    expect(getDueReviewCount({ due_concepts: [{}, {}] } as never)).toBe(2);
    expect(getDueReviewCount({ queue: [{}, {}, {}] } as never)).toBe(3);
  });

  it("deduplicates reminders per calendar day", () => {
    expect(shouldSendReviewReminder(0, null, "2026-12-29")).toBe(false);
    expect(shouldSendReviewReminder(3, "2026-12-29", "2026-12-29")).toBe(false);
    expect(shouldSendReviewReminder(3, "2026-12-28", "2026-12-29")).toBe(true);
  });

  it("calls Electron desktop bridge when available", () => {
    const notifyReviewReminder = vi.fn();
    (window as { bobodanDesktop?: BobodanDesktopBridge }).bobodanDesktop = { notifyReviewReminder };

    expect(sendDesktopReviewReminder(4, "高数资料库")).toBe(true);
    expect(notifyReviewReminder).toHaveBeenCalledWith(
      expect.objectContaining({ dueCount: 4, title: "「高数资料库」有 4 项待复习" }),
    );
  });
});
