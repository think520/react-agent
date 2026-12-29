import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import { useBackendHealth } from "./useBackendHealth";

describe("useBackendHealth", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("applies 1.5s silent grace, 10s manual retry, and invokes onReconnected on recovery", async () => {
    vi.useFakeTimers();
    const healthSpy = vi.spyOn(api, "health");
    healthSpy
      .mockRejectedValueOnce(new Error("offline"))
      .mockRejectedValueOnce(new Error("offline"))
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue({ status: "ok" } as never);
    const onReconnected = vi.fn();

    const { result } = renderHook(() => useBackendHealth(onReconnected));
    await act(async () => {
      await Promise.resolve();
    });

    expect(result.current.state).toBe("disconnected");
    expect(result.current.showBanner).toBe(false);
    expect(result.current.showManualRetry).toBe(false);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(result.current.showBanner).toBe(true);
    expect(result.current.showManualRetry).toBe(false);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(8500);
    });
    expect(result.current.showManualRetry).toBe(true);

    // Next retry (at 17s total: 2s + 5s + 10s) succeeds and triggers onReconnected.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8000);
    });
    expect(result.current.state).toBe("connected");
    expect(result.current.showBanner).toBe(false);
    expect(result.current.showManualRetry).toBe(false);
    expect(onReconnected).toHaveBeenCalledTimes(1);
  });
});
