import { describe, expect, it, vi } from "vitest";

import { AnimClock } from "./animClock";

describe("AnimClock", () => {
  it("uses 25fps (40ms) in foreground and 10fps (100ms) in background", () => {
    vi.useFakeTimers();
    const clock = new AnimClock();
    const listener = vi.fn();

    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.documentElement.dataset.motion = "normal";

    const unsub = clock.subscribe(listener);
    expect(clock.intervalMs).toBe(40);

    vi.advanceTimersByTime(120);
    expect(listener.mock.calls.length).toBeGreaterThanOrEqual(3);

    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(clock.intervalMs).toBe(100);

    unsub();
    expect(clock.subscriberCount).toBe(0);
    expect(clock.intervalMs).toBe(0);
    vi.useRealTimers();
  });

  it("pauses completely when data-motion is reduced", () => {
    vi.useFakeTimers();
    const clock = new AnimClock();
    const listener = vi.fn();
    document.documentElement.dataset.motion = "reduced";

    const unsub = clock.subscribe(listener);
    expect(clock.intervalMs).toBe(0);
    vi.advanceTimersByTime(500);
    expect(listener).not.toHaveBeenCalled();

    unsub();
    delete document.documentElement.dataset.motion;
    vi.useRealTimers();
  });
});
