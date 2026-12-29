import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useAnimatePresence } from "./useAnimatePresence";

describe("useAnimatePresence", () => {
  it("keeps element mounted during exitMs before unmounting", () => {
    vi.useFakeTimers();
    delete document.documentElement.dataset.motion;

    const { result, rerender } = renderHook(
      ({ open }: { open: boolean }) => useAnimatePresence(open, 120),
      { initialProps: { open: true } },
    );

    expect(result.current.shouldRender).toBe(true);

    rerender({ open: false });
    expect(result.current.shouldRender).toBe(true);
    expect(result.current.phase).toBe("exiting");

    act(() => {
      vi.advanceTimersByTime(120);
    });
    expect(result.current.shouldRender).toBe(false);
    vi.useRealTimers();
  });

  it("unmounts immediately when reduced motion is enabled", () => {
    document.documentElement.dataset.motion = "reduced";
    const { result, rerender } = renderHook(
      ({ open }: { open: boolean }) => useAnimatePresence(open, 120),
      { initialProps: { open: true } },
    );

    rerender({ open: false });
    expect(result.current.shouldRender).toBe(false);
    delete document.documentElement.dataset.motion;
  });
});
