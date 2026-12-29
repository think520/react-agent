import { Children, Fragment, isValidElement, type AnchorHTMLAttributes, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";

import { SafeMarkdownLink } from "../../lib/markdownLinks";
import { MARKDOWN_REHYPE_PLUGINS, MARKDOWN_REMARK_PLUGINS, normalizeMathDelimiters } from "../../lib/markdownMath";

const UNCLEAR_SPLIT_RE = /(\[\s*模糊\s*\]|【\s*模糊\s*】)/g;
const UNCLEAR_MATCH_RE = /\[\s*模糊\s*\]|【\s*模糊\s*】/g;

export function countUnclearMarks(markdown: string): number {
  if (!markdown) return 0;
  const matches = markdown.match(UNCLEAR_MATCH_RE);
  return matches ? matches.length : 0;
}

export function findNextUnclearRange(markdown: string, fromOffset: number): { start: number; end: number } | null {
  if (!markdown) return null;
  const regex = new RegExp(UNCLEAR_MATCH_RE.source, "g");
  let first: { start: number; end: number } | null = null;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(markdown)) !== null) {
    const range = { start: match.index, end: match.index + match[0].length };
    if (!first) first = range;
    if (match.index >= fromOffset) return range;
  }
  return first;
}

function highlightUnclear(children: ReactNode): ReactNode {
  return Children.map(children, (child, idx) => {
    if (typeof child === "string") {
      if (!child.includes("模糊")) return child;
      const parts = child.split(UNCLEAR_SPLIT_RE);
      if (parts.length === 1) return child;
      return (
        <Fragment key={idx}>
          {parts.map((part, partIndex) => (
            partIndex % 2 === 1
              ? <mark key={partIndex} className="note-unclear-mark">[模糊]</mark>
              : part
          ))}
        </Fragment>
      );
    }
    if (isValidElement<{ children?: ReactNode }>(child) && child.props?.children !== undefined) {
      // Never rewrite inside rendered KaTeX or code elements.
      const cls = String((child.props as { className?: string }).className || "");
      if (cls.includes("katex") || child.type === "code" || child.type === "pre") return child;
      return child;
    }
    return child;
  });
}

const PREVIEW_COMPONENTS = {
  a: ({ href, children, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <SafeMarkdownLink {...rest} href={href}>{highlightUnclear(children)}</SafeMarkdownLink>
  ),
  p: ({ children }: { children?: ReactNode }) => <p>{highlightUnclear(children)}</p>,
  li: ({ children }: { children?: ReactNode }) => <li>{highlightUnclear(children)}</li>,
  blockquote: ({ children }: { children?: ReactNode }) => <blockquote>{highlightUnclear(children)}</blockquote>,
  td: ({ children }: { children?: ReactNode }) => <td>{highlightUnclear(children)}</td>,
  th: ({ children }: { children?: ReactNode }) => <th>{highlightUnclear(children)}</th>,
  strong: ({ children }: { children?: ReactNode }) => <strong>{highlightUnclear(children)}</strong>,
  em: ({ children }: { children?: ReactNode }) => <em>{highlightUnclear(children)}</em>,
  h1: ({ children }: { children?: ReactNode }) => <h1>{highlightUnclear(children)}</h1>,
  h2: ({ children }: { children?: ReactNode }) => <h2>{highlightUnclear(children)}</h2>,
  h3: ({ children }: { children?: ReactNode }) => <h3>{highlightUnclear(children)}</h3>,
  h4: ({ children }: { children?: ReactNode }) => <h4>{highlightUnclear(children)}</h4>,
};

interface NoteMarkdownPreviewProps {
  markdown: string;
}

export function NoteMarkdownPreview({ markdown }: NoteMarkdownPreviewProps) {
  return (
    <ReactMarkdown
      remarkPlugins={MARKDOWN_REMARK_PLUGINS}
      rehypePlugins={MARKDOWN_REHYPE_PLUGINS}
      components={PREVIEW_COMPONENTS}
    >
      {normalizeMathDelimiters(markdown)}
    </ReactMarkdown>
  );
}
