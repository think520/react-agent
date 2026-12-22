import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  BobodanEmblem,
  LibraryFileIcon,
  NavChatIcon,
  NavLibraryIcon,
  NavMapIcon,
  NavNotesIcon,
  NavPracticeIcon,
  NavReviewIcon,
  detectLibraryFileKind,
} from "./BobodanIcons";

describe("BobodanIcons", () => {
  it("classifies library file extensions and scanned PDFs cleanly", () => {
    expect(detectLibraryFileKind("01_bayes.md", "complete")).toBe("markdown");
    expect(detectLibraryFileKind("lecture.pdf", "complete")).toBe("pdf");
    expect(detectLibraryFileKind("scanned.pdf", "empty")).toBe("pdf-scan");
    expect(detectLibraryFileKind("slides.pptx", "complete")).toBe("pptx");
    expect(detectLibraryFileKind("report.docx", "complete")).toBe("docx");
    expect(detectLibraryFileKind("board.png")).toBe("image");
    expect(detectLibraryFileKind("archive.bin")).toBe("generic");
  });

  it("renders bespoke Duotone navigation icons, file icons, and vector emblem", () => {
    const { container } = render(
      <div>
        <NavChatIcon />
        <NavPracticeIcon />
        <NavReviewIcon />
        <NavMapIcon />
        <NavNotesIcon />
        <NavLibraryIcon />
        <LibraryFileIcon fileName="04_scanned.pdf" extractionStatus="empty" />
        <LibraryFileIcon fileName="slides.pptx" />
        <LibraryFileIcon fileName="notes.md" />
        <BobodanEmblem />
      </div>,
    );

    expect(container.querySelectorAll("svg.bobo-icon")).toHaveLength(6);
    expect(container.querySelectorAll(".bobo-icon-tone").length).toBeGreaterThanOrEqual(6);
    expect(container.querySelector("svg.bobo-file-pdf-scan")).not.toBeNull();
    expect(container.querySelector("svg.bobo-file-pptx")).not.toBeNull();
    expect(container.querySelector("svg.bobo-file-markdown")).not.toBeNull();
    expect(container.querySelector("svg.bobo-emblem")).not.toBeNull();
  });
});
