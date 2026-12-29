/**
 * Top-level Markdown block splitter for streaming block-freeze rendering (Wave C1).
 *
 * Splits normalized Markdown into independent top-level blocks on blank lines
 * while keeping fenced code blocks (``` / ~~~) and display math blocks ($$...$$)
 * intact so only the active tail block(s) re-parse during token streaming.
 */

const BLOCK_CACHE_LIMIT = 256;
const blockCache = new Map<string, string[]>();

export function splitMarkdownBlocks(content: string): string[] {
  if (!content) return [];
  const cached = blockCache.get(content);
  if (cached) return cached;

  const lines = content.split(/\r?\n/);
  const blocks: string[] = [];
  let current: string[] = [];
  let fenceChar = "";
  let fenceLen = 0;
  let inDisplayMath = false;

  const flush = () => {
    if (!current.length) return;
    const text = current.join("\n").trimEnd();
    if (text.trim()) blocks.push(text);
    current = [];
  };

  for (const line of lines) {
    const trimmed = line.trim();

    if (!inDisplayMath) {
      const fenceMatch = /^(`{3,}|~{3,})/.exec(trimmed);
      if (fenceMatch) {
        const ch = fenceMatch[1][0];
        const len = fenceMatch[1].length;
        if (!fenceChar) {
          fenceChar = ch;
          fenceLen = len;
        } else if (fenceChar === ch && len >= fenceLen && trimmed.slice(len).trim() === "") {
          fenceChar = "";
          fenceLen = 0;
        }
        current.push(line);
        continue;
      }
    }

    if (!fenceChar) {
      if (trimmed === "$$") {
        inDisplayMath = !inDisplayMath;
        current.push(line);
        continue;
      }
      if (trimmed.startsWith("$$") && trimmed.endsWith("$$") && trimmed.length > 4) {
        current.push(line);
        continue;
      }
      if (!inDisplayMath && trimmed.startsWith("$$") && !trimmed.slice(2).includes("$$")) {
        inDisplayMath = true;
        current.push(line);
        continue;
      }
      if (inDisplayMath && trimmed.endsWith("$$")) {
        inDisplayMath = false;
        current.push(line);
        continue;
      }
    }

    if (!fenceChar && !inDisplayMath && trimmed === "") {
      flush();
      continue;
    }

    current.push(line);
  }
  flush();

  if (blockCache.size >= BLOCK_CACHE_LIMIT) {
    const oldest = blockCache.keys().next().value;
    if (oldest !== undefined) blockCache.delete(oldest);
  }
  blockCache.set(content, blocks);
  return blocks;
}

const derivedCache = new WeakMap<object, Map<string, unknown>>();

export function getOrComputeDerived<T>(owner: object, key: string, compute: () => T): T {
  let map = derivedCache.get(owner);
  if (!map) {
    map = new Map<string, unknown>();
    derivedCache.set(owner, map);
  }
  if (map.has(key)) return map.get(key) as T;
  const value = compute();
  map.set(key, value);
  return value;
}
