import type { AnchorHTMLAttributes } from "react";
import type { Components } from "react-markdown";

const ALLOWED_EXTERNAL_SCHEMES = new Set(["http:", "https:", "mailto:"]);
// Strip ASCII control characters and whitespace before scheme inspection to block `java\tscript:` etc.
// eslint-disable-next-line no-control-regex
const CONTROL_AND_SPACE_RE = /[\u0000-\u001f\u007f\s]+/g;
const SCHEME_PREFIX_RE = /^([a-zA-Z][a-zA-Z0-9+.-]*:)/;

export interface SanitizedHref {
  href: string | null;
  isExternal: boolean;
}

/**
 * Sanitize a Markdown link target:
 * - Allows `http:`, `https:`, and `mailto:` as external links (`target="_blank"`).
 * - Preserves internal/hash/relative paths (`#...`, `/...`, `./...`, `../...`, plain slugs).
 * - Blocks `javascript:`, `data:`, `vbscript:`, `file:`, protocol-relative `//`, and unknown schemes.
 */
export function sanitizeMarkdownHref(rawHref: string | undefined): SanitizedHref {
  const trimmed = (rawHref || "").trim();
  if (!trimmed) {
    return { href: null, isExternal: false };
  }
  const normalized = trimmed.replace(CONTROL_AND_SPACE_RE, "");
  if (!normalized || normalized.startsWith("//")) {
    return { href: null, isExternal: false };
  }
  if (normalized.startsWith("#") || normalized.startsWith("/") || normalized.startsWith("./") || normalized.startsWith("../")) {
    return { href: trimmed, isExternal: false };
  }
  const schemeMatch = SCHEME_PREFIX_RE.exec(normalized);
  if (schemeMatch) {
    const scheme = schemeMatch[1].toLowerCase();
    if (ALLOWED_EXTERNAL_SCHEMES.has(scheme)) {
      return { href: trimmed, isExternal: true };
    }
    return { href: null, isExternal: false };
  }
  // Relative path without explicit scheme (e.g. `chapter1.md`) — block if a stray colon appears before `/`.
  const firstSlash = normalized.indexOf("/");
  const firstColon = normalized.indexOf(":");
  if (firstColon !== -1 && (firstSlash === -1 || firstColon < firstSlash)) {
    return { href: null, isExternal: false };
  }
  return { href: trimmed, isExternal: false };
}

/** Safe Markdown anchor renderer: opens external links safely and neutralizes dangerous schemes. */
export function SafeMarkdownLink({ href, children, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement>) {
  const { href: safeHref, isExternal } = sanitizeMarkdownHref(href);
  if (!safeHref) {
    return <span data-blocked-link="true">{children}</span>;
  }
  if (isExternal) {
    return (
      <a {...rest} href={safeHref} target="_blank" rel="noreferrer noopener">
        {children}
      </a>
    );
  }
  return (
    <a {...rest} href={safeHref}>
      {children}
    </a>
  );
}

/** Drop-in `components` map for `<ReactMarkdown>` instances that only need safe link handling. */
export const SAFE_MARKDOWN_COMPONENTS: Components = {
  a: SafeMarkdownLink,
};
