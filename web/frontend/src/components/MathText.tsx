import ReactMarkdown from "react-markdown";

import { SafeMarkdownLink } from "../lib/markdownLinks";
import {
  MARKDOWN_REHYPE_PLUGINS,
  MARKDOWN_REMARK_PLUGINS,
  hasMathMarkup,
  normalizeMathDelimiters,
} from "../lib/markdownMath";

/**
 * 轻量公式文本渲染器：普通中文零开销直出，检测到数学标记时经 KaTeX 渲染，
 * 去掉外层 `<p>` 以安全嵌入标题、按钮、选项或段落中。
 */
export function MathText({ text }: { text: string }) {
  if (!hasMathMarkup(text)) return <>{text}</>;
  return (
    <span className="math-text">
      <ReactMarkdown
        remarkPlugins={MARKDOWN_REMARK_PLUGINS}
        rehypePlugins={MARKDOWN_REHYPE_PLUGINS}
        components={{ a: SafeMarkdownLink, p: ({ children }) => <>{children}</> }}
      >
        {normalizeMathDelimiters(text)}
      </ReactMarkdown>
    </span>
  );
}
