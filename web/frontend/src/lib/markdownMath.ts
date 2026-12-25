import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import type { PluggableList } from "unified";

/**
 * KaTeX 配置：
 * - `strict: false`：允许中文教材 / DeepSeek OCR 公式中夹带中文文本（如 `\text{典型动量系数}`）不报警告；
 * - `throwOnError: false`：模型写出不规范 LaTeX 时优雅降级展示，绝不白屏崩溃。
 */
export const KATEX_OPTIONS = {
  strict: false,
  throwOnError: false,
  errorColor: "var(--danger)",
} as const;

export const MARKDOWN_REMARK_PLUGINS: PluggableList = [remarkGfm, remarkMath];
export const MARKDOWN_REHYPE_PLUGINS: PluggableList = [[rehypeKatex, KATEX_OPTIONS]];

/**
 * 匹配围栏代码块（``` / ~~~）或行内代码（`...`），确保代码块内的 `\(...\)`、`\[...\]` 与 `$$...$$` 原样保留。
 */
const CODE_SEGMENT_RE = /(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`)/g;

/**
 * 将普通文本中的 LaTeX `\[ ... \]`、`\( ... \)` 及独立单行 `$$ ... $$` 归一化为 remark-math 可识别的格式。
 *
 * - 兼容 DeepSeek `/v1/tools/ocr` 返回的 `\(L(\theta)\)`、`\[\theta_{t+1} = ...\]`；
 * - remark-math@6 会将单行 `$$a=b\tag{*}$$` 当作 inlineMath（导致 `\tag{*}` 触发 ParseError），
 *   因此将独占一行的单行 `$$...$$` 升格为多行块级 `\n$$\n...\n$$\n`；
 * - 严格跳过围栏代码块与行内代码，不误伤代码与 `[Sxxxxxx]` 引用。
 */
export function normalizeMathDelimiters(markdown: string): string {
  if (!markdown || (!markdown.includes("\\(") && !markdown.includes("\\[") && !markdown.includes("$$"))) {
    return markdown;
  }

  return markdown
    .split(CODE_SEGMENT_RE)
    .map((segment, index) => {
      // Odd capture groups are code blocks / inline code — keep untouched.
      if (index % 2 === 1) return segment;
      const converted = segment
        .replace(/\\\[([\s\S]*?)\\\]/g, (_match, inner: string) => {
          const body = inner.trim();
          return body ? `\n$$\n${body}\n$$\n` : "";
        })
        .replace(/\\\((.+?)\\\)/g, (_match, inner: string) => {
          const body = inner.trim();
          return body ? `$${body}$` : "";
        });
      // 将独立一行的单行 `$$ ... $$` 升格为块级多行形式（支持 \tag{*} / \begin{aligned} 等 display-mode 宏）。
      return converted.replace(
        /(^|\r?\n)[ \t]*\$\$[ \t]*([^\r\n]+?)[ \t]*\$\$[ \t]*(?=\r?\n|$)/g,
        (full, leading: string, inner: string) => {
          if (inner.includes("$$")) return full;
          const body = inner.trim();
          return body ? `${leading}\n$$\n${body}\n$$\n` : full;
        },
      );
    })
    .join("");
}

/** 解码片段文本中常见的 HTML 实体（如检索试跑片段里的 `&lt;` / `&gt;` / `&amp;`）。 */
export function decodeHtmlEntities(text: string): string {
  if (!text || !text.includes("&")) return text;
  return text
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&")
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&nbsp;/g, " ");
}

/** 轻量判断短文本（如题干、选项、批改反馈）是否包含数学公式标记。 */
export function hasMathMarkup(text: string): boolean {
  if (!text) return false;
  return /\\[([]|\$\$[\s\S]+?\$\$|\$[^$\n]+\$/.test(text);
}
