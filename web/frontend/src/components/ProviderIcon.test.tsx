import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { formatContextWindow, resolveProviderIconKey } from "../lib/providerIcons";
import type { ProviderSummary } from "../types";
import { ModelSelect } from "./ModelSelect";
import { ProviderIcon } from "./ProviderIcon";

afterEach(() => {
  cleanup();
});

describe("resolveProviderIconKey", () => {
  it("resolves direct provider aliases and coding/token-plan suffixes", () => {
    expect(resolveProviderIconKey("deepseek")).toBe("deepseek");
    expect(resolveProviderIconKey("deepseek-responses")).toBe("deepseek");
    expect(resolveProviderIconKey("dashscope")).toBe("qwen");
    expect(resolveProviderIconKey("anthropic")).toBe("anthropic");
    expect(resolveProviderIconKey("claude")).toBe("anthropic");
    expect(resolveProviderIconKey("volcengine")).toBe("volcengine");
    expect(resolveProviderIconKey("mimo")).toBe("xiaomimimo");
    expect(resolveProviderIconKey("mimo-token-plan")).toBe("xiaomimimo");
    expect(resolveProviderIconKey("kimi-coding")).toBe("kimi");
    expect(resolveProviderIconKey("zhipu-coding")).toBe("zhipu");
    expect(resolveProviderIconKey("minimax")).toBe("minimax");
    expect(resolveProviderIconKey("minimax-token-plan")).toBe("minimax");
    expect(resolveProviderIconKey("xai")).toBe("xai");
    expect(resolveProviderIconKey("grok")).toBe("xai");
    expect(resolveProviderIconKey("siliconflow")).toBe("siliconcloud");
  });

  it("infers real model brand icon inside aggregator and custom providers", () => {
    expect(resolveProviderIconKey("openrouter", "openai/gpt-5.6-sol")).toBe("openai");
    expect(resolveProviderIconKey("openrouter", "anthropic/claude-sonnet-5")).toBe("anthropic");
    expect(resolveProviderIconKey("siliconflow", "deepseek-ai/DeepSeek-V3")).toBe("deepseek");
    expect(resolveProviderIconKey("together", "Qwen/Qwen3-235B")).toBe("qwen");
    expect(resolveProviderIconKey("custom-proxy", "gemini-2.5-pro")).toBe("gemini");
    expect(resolveProviderIconKey("custom-proxy", "glm-5")).toBe("zhipu");
    expect(resolveProviderIconKey("custom-proxy", "kimi-k2")).toBe("kimi");
    expect(resolveProviderIconKey("custom-proxy", "grok-3")).toBe("xai");
    expect(resolveProviderIconKey("custom-proxy", "doubao-pro")).toBe("volcengine");
    expect(resolveProviderIconKey("custom-proxy", "step-2-16k")).toBe("stepfun");
    expect(resolveProviderIconKey("custom-proxy", "hunyuan-turbo")).toBe("hunyuan");
    expect(resolveProviderIconKey("custom-proxy", "baichuan-4")).toBe("baichuan");
    expect(resolveProviderIconKey("custom-proxy", "mistral-large")).toBe("mistral");
    expect(resolveProviderIconKey("custom-proxy", "mimo-v2")).toBe("xiaomimimo");
  });

  it("returns undefined for unknown providers without recognizable modelId", () => {
    expect(resolveProviderIconKey("my-unknown-gateway")).toBeUndefined();
    expect(resolveProviderIconKey("my-unknown-gateway", "acme-model-v1")).toBeUndefined();
  });
});

describe("ProviderIcon", () => {
  it("renders brand SVG icon and neutral fallback SVG for unknown providers", () => {
    const { container, rerender } = render(<ProviderIcon provider="openrouter" modelId="anthropic/claude-sonnet-5" />);
    const brandSvg = container.querySelector("svg");
    expect(brandSvg?.getAttribute("data-provider-icon")).toBe("anthropic");

    rerender(<ProviderIcon provider="unknown-vendor" />);
    const fallbackSvg = container.querySelector("svg");
    expect(fallbackSvg?.getAttribute("data-provider-icon")).toBe("fallback");
    expect(fallbackSvg?.querySelector("rect")).toBeTruthy();
  });
});

describe("formatContextWindow", () => {
  it("formats token counts cleanly for badges", () => {
    expect(formatContextWindow(1_000_000)).toBe("1M");
    expect(formatContextWindow(1_048_576)).toBe("1M");
    expect(formatContextWindow(1_050_000)).toBe("1M");
    expect(formatContextWindow(2_000_000)).toBe("2M");
    expect(formatContextWindow(10_000_000)).toBe("10M");
    expect(formatContextWindow(500_000)).toBe("500K");
    expect(formatContextWindow(262_144)).toBe("262K");
    expect(formatContextWindow(204_800)).toBe("205K");
    expect(formatContextWindow(200_000)).toBe("200K");
    expect(formatContextWindow(131_072)).toBe("131K");
    expect(formatContextWindow(128_000)).toBe("128K");
    expect(formatContextWindow(null)).toBe("");
    expect(formatContextWindow(0)).toBe("");
  });
});

describe("ModelSelect icons and context badges", () => {
  it("renders brand icon and context window badge in dropdown options", () => {
    const providers: ProviderSummary[] = [
      {
        name: "openrouter",
        configured: true,
        models: [
          { id: "anthropic/claude-sonnet-5", name: "Claude Sonnet 5", context_window: 1_000_000 },
          { id: "openai/gpt-5.6-sol", name: "GPT-5.6 Sol", context_window: 200_000 },
        ],
      },
    ];

    render(
      <ModelSelect
        providers={providers}
        value="openrouter::anthropic/claude-sonnet-5"
        onChange={() => {}}
        label="模型"
      />,
    );

    const trigger = screen.getByRole("button", { name: "模型" });
    expect(trigger.querySelector('svg[data-provider-icon="anthropic"]')).toBeTruthy();

    fireEvent.click(trigger);
    expect(screen.getByText("1M")).toBeTruthy();
    expect(screen.getByText("200K")).toBeTruthy();
    const optionIcons = document.querySelectorAll('.dropdown-item svg[data-provider-icon]');
    const keys = Array.from(optionIcons).map((el) => el.getAttribute("data-provider-icon"));
    expect(keys).toContain("anthropic");
    expect(keys).toContain("openai");
  });
});
