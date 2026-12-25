"""One-way context-level secret redaction (adapted from Alma secretRedaction.ts).

Redacts accidental API keys, bearer tokens, and password assignments from tool outputs
before they enter LLM context or session logs, while skipping long base64 image payloads
so multimodal data URIs are never corrupted.
"""

from __future__ import annotations

import re

_BASE64_OR_DATA_URI_RE = re.compile(
    r"(?:data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=_-]{64,}|[A-Za-z0-9+/=_-]{200,})"
)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Well-known token prefixes
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), "[REDACTED_API_KEY]"),
    # Authorization headers
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/-]{16,}={0,2}"), r"\1[REDACTED]"),
    # Explicit key/value assignments
    (
        re.compile(
            r"""(?i)\b((?:api[_-]?key|access[_-]?token|secret[_-]?key|client[_-]?secret|password|passwd|auth[_-]?token)\s*[:=]\s*["']?)([^\s"',;}{]{8,})(["']?)"""
        ),
        r"\1[REDACTED]\3",
    ),
)


def _redact_plain_segment(segment: str) -> str:
    out = segment
    for pattern, replacement in _SECRET_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def redact_secrets_text(text: str) -> str:
    """Redact credentials in `text` without touching long base64/image blobs."""
    if not text:
        return text
    parts: list[str] = []
    last = 0
    for match in _BASE64_OR_DATA_URI_RE.finditer(text):
        if match.start() > last:
            parts.append(_redact_plain_segment(text[last:match.start()]))
        parts.append(match.group(0))
        last = match.end()
    if last < len(text):
        parts.append(_redact_plain_segment(text[last:]))
    return "".join(parts)
