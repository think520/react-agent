import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../../../lib/api";
import type { UserPreferences } from "../../../types";
import { AppearanceSection } from "./AppearanceSection";

const baseAppearance: UserPreferences["appearance"] = {
  reading_font: "noto-serif",
  custom_font_family: "",
  custom_font_file: "",
  body_font_size: 16,
  content_width: 720,
  paper_texture: true,
  session_density: "comfortable",
  motion: "system",
  theme: "light",
  contrast: "normal",
};

beforeEach(() => {
  vi.restoreAllMocks();
});

afterEach(cleanup);

describe("AppearanceSection", () => {
  it("supports switching to LXGW WenKai and shows the live preview card", () => {
    const patch = vi.fn();
    render(<AppearanceSection appearance={baseAppearance} patch={patch} />);

    expect(screen.getByLabelText("阅读字体实时对比预览")).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: "霞鹜文楷" }));
    expect(patch).toHaveBeenCalledWith({ appearance: { reading_font: "lxgw-wenkai" } });
  });

  it("allows picking a quick system font and uploading a local font file in custom mode", async () => {
    const patch = vi.fn();
    vi.spyOn(api, "customFonts").mockResolvedValue({ fonts: [] });
    const uploadSpy = vi.spyOn(api, "uploadCustomFont").mockResolvedValue({
      font: {
        id: "12345678_DemoFont.woff2",
        filename: "DemoFont.woff2",
        family: "DemoFont",
        format: "woff2",
        mime_type: "font/woff2",
        size_bytes: 204800,
        url: "/api/settings/fonts/12345678_DemoFont.woff2",
      },
    });

    render(
      <AppearanceSection
        appearance={{ ...baseAppearance, reading_font: "custom" }}
        patch={patch}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "霞鹜文楷等宽" }));
    expect(patch).toHaveBeenCalledWith({
      appearance: {
        reading_font: "custom",
        custom_font_family: "LXGW WenKai Mono",
        custom_font_file: "",
      },
    });

    const input = document.querySelector<HTMLInputElement>('input[type="file"]');
    expect(input).toBeTruthy();
    const file = new File([new Uint8Array([119, 79, 70, 50, 0, 1, 0, 0])], "DemoFont.woff2", { type: "font/woff2" });
    fireEvent.change(input!, { target: { files: [file] } });

    await waitFor(() => {
      expect(uploadSpy).toHaveBeenCalledWith(file);
    });
    expect(patch).toHaveBeenLastCalledWith({
      appearance: {
        reading_font: "custom",
        custom_font_family: "DemoFont",
        custom_font_file: "12345678_DemoFont.woff2",
      },
    });
  });
});
