/**
 * W1 E7 第二批：把阅读器里的选区变成**锚点**（四元组 + 引文）。
 *
 * 关键取舍：DOM 里的文字是**渲染后**的（markdown 的 `**`、`#` 都不见了），
 * 而分段文本是原文 —— 偏移只有在原文里真的找得到才算数；找不到就如实存 null，
 * 不编一个一存进去就会在重锚定时失效的偏移。
 */

export interface AnchorSection {
  chunk_id: string;
  text: string;
  heading?: string | null;
}

export interface AnchorDraft {
  chunk_id: string;
  quote: string;
  char_start: number | null;
  char_end: number | null;
}

const MAX_QUOTE = 1200;

function collapse(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

function stripMarkdownTokens(text: string): string {
  return collapse(
    text
      .replace(/```[\s\S]*?```/g, (block) => block.replace(/```[^\n]*/g, " "))
      .replace(/[*_`~#>]+/g, " ")
      .replace(/\$\$?/g, " "),
  );
}

/** 在**原文**里找引文的位置；找不到返回 null（不猜）。 */
export function resolveQuoteOffsets(
  sectionText: string,
  quote: string,
): { char_start: number; char_end: number } | null {
  const needle = collapse(quote);
  if (!needle) return null;

  const exact = sectionText.indexOf(quote.trim());
  if (exact >= 0) {
    return { char_start: exact, char_end: exact + quote.trim().length };
  }

  // 渲染会把连续空白压成一个空格：把两边都压过之后再找，
  // 命中时按"压缩后的比例"不成立，所以只在长度一致时采用。
  const collapsedText = collapse(sectionText);
  const found = collapsedText.indexOf(needle);
  if (found >= 0 && collapsedText.length === sectionText.length) {
    return { char_start: found, char_end: found + needle.length };
  }
  if (found >= 0) {
    // 文本长度变了（说明确实有空白差异）：偏移不可靠，如实返回 null。
    return null;
  }
  return null;
}

function nearestOriginalHeading(element: Element | null, originalRoot: Element): string {
  if (!element) return "";
  const headings = Array.from(originalRoot.querySelectorAll("h1, h2, h3, h4, h5, h6"));
  let matched = "";
  for (const heading of headings) {
    const rel = heading.compareDocumentPosition(element);
    if (heading === element || heading.contains(element) || (rel & Node.DOCUMENT_POSITION_FOLLOWING)) {
      matched = collapse(heading.textContent || "");
    }
  }
  return matched;
}

function resolveSectionFromQuote(
  quote: string,
  sections: AnchorSection[],
  element: Element | null,
  originalRoot: Element | null,
): AnchorDraft | null {
  if (!sections.length) return null;

  // 1. 精确原文偏移匹配
  for (const section of sections) {
    const offsets = resolveQuoteOffsets(section.text, quote);
    if (offsets) {
      return {
        chunk_id: section.chunk_id,
        quote,
        char_start: offsets.char_start,
        char_end: offsets.char_end,
      };
    }
  }

  // 2. 折叠空白后的原文子串匹配
  const needle = collapse(quote);
  for (const section of sections) {
    if (collapse(section.text).includes(needle)) {
      return { chunk_id: section.chunk_id, quote, char_start: null, char_end: null };
    }
  }

  // 3. 剥离 Markdown / 公式定界符后的渲染文本匹配
  const strippedNeedle = stripMarkdownTokens(quote);
  if (strippedNeedle.length >= 2) {
    for (const section of sections) {
      const strippedSection = stripMarkdownTokens(section.text);
      if (strippedSection.includes(strippedNeedle)) {
        return { chunk_id: section.chunk_id, quote, char_start: null, char_end: null };
      }
    }
    // 长公式/多行选区可能因 KaTeX 渲染字符差异导致整段不完全相等，用首尾片段定位所属小节。
    const probe = strippedNeedle.slice(0, 18).trim();
    if (probe.length >= 4) {
      for (const section of sections) {
        if (stripMarkdownTokens(section.text).includes(probe)) {
          return { chunk_id: section.chunk_id, quote, char_start: null, char_end: null };
        }
      }
    }
  }

  // 4. 原文视图兜底：按最近的上级标题定位小节，再退回首个小节（绝不编造字符偏移）
  if (originalRoot) {
    const headingText = nearestOriginalHeading(element, originalRoot);
    if (headingText) {
      const byHeading = sections.find(
        (item) => item.heading && collapse(item.heading) === headingText,
      );
      if (byHeading) {
        return { chunk_id: byHeading.chunk_id, quote, char_start: null, char_end: null };
      }
    }
    return { chunk_id: sections[0].chunk_id, quote, char_start: null, char_end: null };
  }

  return null;
}

/** 从 DOM 选区得到锚点草稿：chunk_id 优先取最近的分段，原文视图则反查所属小节。 */
export function anchorDraftFromRange(
  range: Range | null,
  sections: AnchorSection[],
): AnchorDraft | null {
  if (!range) return null;
  const quote = collapse(range.toString()).slice(0, MAX_QUOTE);
  if (!quote) return null;

  const start = range.startContainer;
  const element = (start.nodeType === Node.ELEMENT_NODE ? (start as Element) : start.parentElement);
  const section = element?.closest?.("[data-chunk-id]") as HTMLElement | null;
  const chunkId = section?.dataset?.chunkId || "";
  if (chunkId) {
    const raw = sections.find((item) => item.chunk_id === chunkId)?.text ?? "";
    const offsets = resolveQuoteOffsets(raw, quote);
    return {
      chunk_id: chunkId,
      quote,
      char_start: offsets ? offsets.char_start : null,
      char_end: offsets ? offsets.char_end : null,
    };
  }

  const originalRoot = element?.closest?.(".reader-original") ?? null;
  return resolveSectionFromQuote(quote, sections, element, originalRoot);
}
