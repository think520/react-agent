import { describe, expect, it } from "vitest";

import { extractDroppedFiles } from "./dropFiles";

function makeFileEntry(name: string, content = "hello") {
  const file = new File([content], name, { type: "text/markdown" });
  return {
    isFile: true,
    isDirectory: false,
    name,
    fullPath: `/${name}`,
    file: (resolve: (f: File) => void) => resolve(file),
  };
}

function makeDirEntry(name: string, batches: Array<Array<unknown>>) {
  let cursor = 0;
  return {
    isFile: false,
    isDirectory: true,
    name,
    fullPath: `/${name}`,
    createReader: () => ({
      readEntries: (resolve: (entries: unknown[]) => void) => {
        const next = cursor < batches.length ? batches[cursor++] : [];
        resolve(next);
      },
    }),
  };
}

describe("extractDroppedFiles", () => {
  it("recursively traverses nested folders across multiple readEntries batches and skips system junk", async () => {
    const nested = makeDirEntry("week2", [
      [makeFileEntry("lecture2.md"), makeFileEntry(".DS_Store"), makeFileEntry("Thumbs.db")],
    ]);
    const rootDir = makeDirEntry("course", [
      [makeFileEntry("syllabus.md")],
      [nested, makeFileEntry("notes.txt")],
    ]);

    const fakeDataTransfer = {
      items: [
        { webkitGetAsEntry: () => rootDir },
        { webkitGetAsEntry: () => makeFileEntry("standalone.pdf") },
      ],
      files: [],
    } as unknown as DataTransfer;

    const files = await extractDroppedFiles(fakeDataTransfer);
    expect(files.map((f) => f.name)).toEqual(["syllabus.md", "lecture2.md", "notes.txt", "standalone.pdf"]);
  });

  it("falls back to dataTransfer.files when webkitGetAsEntry is unavailable", async () => {
    const f1 = new File(["a"], "a.md");
    const f2 = new File(["b"], "b.pdf");
    const fakeDataTransfer = {
      items: [],
      files: [f1, f2],
    } as unknown as DataTransfer;

    const files = await extractDroppedFiles(fakeDataTransfer);
    expect(files).toEqual([f1, f2]);
  });

  it("enforces maxFiles limit cleanly", async () => {
    const rootDir = makeDirEntry("many", [
      [makeFileEntry("1.md"), makeFileEntry("2.md"), makeFileEntry("3.md"), makeFileEntry("4.md")],
    ]);
    const fakeDataTransfer = {
      items: [{ webkitGetAsEntry: () => rootDir }],
      files: [],
    } as unknown as DataTransfer;

    const files = await extractDroppedFiles(fakeDataTransfer, { maxFiles: 2 });
    expect(files.map((f) => f.name)).toEqual(["1.md", "2.md"]);
  });
});
