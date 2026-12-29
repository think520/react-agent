import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import type { SettingsSummary } from "../types";
import { OnboardingDialog } from "./OnboardingDialog";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("OnboardingDialog connection status", () => {
  it("does not call a saved provider ready until a real connection test passes", async () => {
    vi.spyOn(api, "providerTest").mockResolvedValue({
      provider: "openai", model: "gpt-test", latency_ms: 42, response_received: true,
    });
    const settings = {
      default_provider: "openai",
      providers: [{ name: "openai", configured: true }],
    } as SettingsSummary;

    render(<OnboardingDialog settings={settings} documents={[]} selectedDocumentIds={[]} onToggleDocument={() => {}} onComplete={() => {}} onSkip={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /下一步/ }));

    expect(screen.getByText("配置已保存，点击下方按钮一键测通。")).toBeTruthy();
    expect(screen.queryByText(/连接正常/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "一键测通" }));
    await waitFor(() => expect(screen.getByText("42ms · 连接正常，可以开始对话和出题。")).toBeTruthy());
    expect(api.providerTest).toHaveBeenCalledWith("openai");
  });
  it("skipping the guide does not submit default preferences", () => {
    const onComplete = vi.fn();
    const onSkip = vi.fn();

    render(<OnboardingDialog settings={null} documents={[]} selectedDocumentIds={[]} onToggleDocument={() => {}} onComplete={onComplete} onSkip={onSkip} />);
    fireEvent.click(screen.getByRole("button", { name: "跳过引导" }));

    expect(onSkip).toHaveBeenCalledOnce();
    expect(onComplete).not.toHaveBeenCalled();
  });
});
