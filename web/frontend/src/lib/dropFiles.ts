/**
 * Recursive drag-and-drop file extraction using `webkitGetAsEntry`.
 *
 * Dropping a folder onto Chromium/Electron normally yields a 0-byte directory
 * stub in `dataTransfer.files`. Capturing `webkitGetAsEntry()` synchronously
 * before awaiting and draining `readEntries()` batches until empty extracts
 * all nested files reliably.
 */

interface WebkitFileEntry {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
  fullPath?: string;
  file?: (success: (file: File) => void, error?: (err: unknown) => void) => void;
  createReader?: () => {
    readEntries: (success: (entries: WebkitFileEntry[]) => void, error?: (err: unknown) => void) => void;
  };
}

interface DataTransferItemWithEntry {
  webkitGetAsEntry?: () => WebkitFileEntry | null;
}

export interface DropFilesOptions {
  maxFiles?: number;
  maxDepth?: number;
}

const IGNORED_FILES = new Set([".ds_store", "thumbs.db", "desktop.ini"]);
const IGNORED_DIRS = new Set([".git", "node_modules", "__pycache__"]);

function readAllDirectoryEntries(entry: WebkitFileEntry): Promise<WebkitFileEntry[]> {
  return new Promise((resolve) => {
    if (!entry.createReader) {
      resolve([]);
      return;
    }
    const reader = entry.createReader();
    const collected: WebkitFileEntry[] = [];
    const readBatch = () => {
      reader.readEntries(
        (batch) => {
          if (!batch || batch.length === 0) {
            resolve(collected);
            return;
          }
          collected.push(...batch);
          readBatch();
        },
        () => resolve(collected),
      );
    };
    readBatch();
  });
}

function readFileFromEntry(entry: WebkitFileEntry): Promise<File | null> {
  return new Promise((resolve) => {
    if (!entry.file) {
      resolve(null);
      return;
    }
    entry.file(
      (file) => resolve(file),
      () => resolve(null),
    );
  });
}

async function walkEntry(
  entry: WebkitFileEntry,
  out: File[],
  depth: number,
  maxFiles: number,
  maxDepth: number,
): Promise<void> {
  if (out.length >= maxFiles || depth > maxDepth) return;
  const lowerName = (entry.name || "").toLowerCase();
  if (entry.isFile) {
    if (IGNORED_FILES.has(lowerName)) return;
    const file = await readFileFromEntry(entry);
    if (file && out.length < maxFiles) {
      out.push(file);
    }
    return;
  }
  if (entry.isDirectory) {
    if (IGNORED_DIRS.has(lowerName)) return;
    const children = await readAllDirectoryEntries(entry);
    for (const child of children) {
      if (out.length >= maxFiles) break;
      await walkEntry(child, out, depth + 1, maxFiles, maxDepth);
    }
  }
}

/**
 * Extract dropped files synchronously capturing `DataTransferItem` entries
 * before any async microtask so Chromium doesn't clear the DataTransfer list.
 */
export async function extractDroppedFiles(
  dataTransfer: DataTransfer | null | undefined,
  options: DropFilesOptions = {},
): Promise<File[]> {
  if (!dataTransfer) return [];
  const maxFiles = options.maxFiles ?? 500;
  const maxDepth = options.maxDepth ?? 16;

  // Snapshot both items->entries and fallback files synchronously before awaiting.
  const fallbackFiles = Array.from(dataTransfer.files || []);
  const entries: WebkitFileEntry[] = [];
  if (dataTransfer.items && dataTransfer.items.length > 0) {
    for (let idx = 0; idx < dataTransfer.items.length; idx += 1) {
      const item = dataTransfer.items[idx] as DataTransferItemWithEntry | undefined;
      const entry = item?.webkitGetAsEntry?.();
      if (entry) entries.push(entry);
    }
  }

  if (entries.length === 0) {
    return fallbackFiles.slice(0, maxFiles);
  }

  const collected: File[] = [];
  for (const entry of entries) {
    if (collected.length >= maxFiles) break;
    await walkEntry(entry, collected, 0, maxFiles, maxDepth);
  }
  return collected;
}

/**
 * Convenience helper for drop handlers: synchronously invokes `onFiles` when
 * only `dataTransfer.files` is available, or asynchronously traverses
 * `webkitGetAsEntry` (capturing entries synchronously before awaiting).
 */
export function resolveDroppedFiles(
  dataTransfer: DataTransfer | null | undefined,
  onFiles: (files: File[]) => void,
  options: DropFilesOptions = {},
): void {
  if (!dataTransfer) return;
  let hasEntryApi = false;
  if (dataTransfer.items && dataTransfer.items.length > 0) {
    for (let idx = 0; idx < dataTransfer.items.length; idx += 1) {
      const item = dataTransfer.items[idx] as DataTransferItemWithEntry | undefined;
      if (typeof item?.webkitGetAsEntry === "function") {
        hasEntryApi = true;
        break;
      }
    }
  }
  if (!hasEntryApi) {
    const files = Array.from(dataTransfer.files || []).slice(0, options.maxFiles ?? 500);
    if (files.length) onFiles(files);
    return;
  }
  void extractDroppedFiles(dataTransfer, options).then((files) => {
    if (files.length) onFiles(files);
  });
}
