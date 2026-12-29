import { cleanup, render, screen } from "@testing-library/react";
import ReactMarkdown from "react-markdown";
import { afterEach, describe, expect, it } from "vitest";

import { SAFE_MARKDOWN_COMPONENTS, sanitizeMarkdownHref } from "./markdownLinks";

afterEach(cleanup);

describe("sanitizeMarkdownHref", () => {
  it("allows http/https/mailto as external links and preserves internal/hash links", () => {
    expect(sanitizeMarkdownHref("https://example.com/docs")).toEqual({
      href: "https://example.com/docs",
      isExternal: true,
    });
    expect(sanitizeMarkdownHref("http://127.0.0.1:8000/help")).toEqual({
      href: "http://127.0.0.1:8000/help",
      isExternal: true,
    });
    expect(sanitizeMarkdownHref("mailto:test@example.com")).toEqual({
      href: "mailto:test@example.com",
      isExternal: true,
    });
    expect(sanitizeMarkdownHref("#section-2")).toEqual({
      href: "#section-2",
      isExternal: false,
    });
    expect(sanitizeMarkdownHref("/library/read/doc-1")).toEqual({
      href: "/library/read/doc-1",
      isExternal: false,
    });
    expect(sanitizeMarkdownHref("./notes.md")).toEqual({
      href: "./notes.md",
      isExternal: false,
    });
  });

  it("blocks dangerous schemes including obfuscated javascript/data/vbscript/file/protocol-relative", () => {
    for (const bad of [
      "javascript:alert(1)",
      "JAVASCRIPT:alert(1)",
      "java\tscript:alert(1)",
      "  data:text/html,<script>alert(1)</script>",
      "vbscript:msgbox(1)",
      "file:///C:/Windows/win.ini",
      "//evil.example/phish",
      "",
      undefined,
    ]) {
      expect(sanitizeMarkdownHref(bad), String(bad)).toEqual({
        href: null,
        isExternal: false,
      });
    }
  });
});

describe("SAFE_MARKDOWN_COMPONENTS", () => {
  it("opens external links in a safe blank target and neutralizes dangerous schemes", () => {
    render(
      <ReactMarkdown components={SAFE_MARKDOWN_COMPONENTS}>
        {"[External](https://example.com) · [Jump](#top) · [Internal](/library) · [Bad](javascript:alert(1))"}
      </ReactMarkdown>,
    );

    const ext = screen.getByRole("link", { name: "External" });
    expect(ext.getAttribute("href")).toBe("https://example.com");
    expect(ext.getAttribute("target")).toBe("_blank");
    expect(ext.getAttribute("rel")).toBe("noreferrer noopener");

    const jump = screen.getByRole("link", { name: "Jump" });
    expect(jump.getAttribute("href")).toBe("#top");
    expect(jump.getAttribute("target")).toBeNull();

    const internal = screen.getByRole("link", { name: "Internal" });
    expect(internal.getAttribute("href")).toBe("/library");
    expect(internal.getAttribute("target")).toBeNull();

    // Dangerous scheme is NOT rendered as a clickable link.
    expect(screen.queryByRole("link", { name: "Bad" })).toBeNull();
    expect(screen.getByText("Bad")).toBeTruthy();
  });
});
