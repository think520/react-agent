"""Markdown parser — heading-aware section splitting.

Uses obsidian.parser for frontmatter extraction.
Splits on #/##/### headings outside fenced code blocks and preserves preamble text.
"""

from __future__ import annotations

import re
from pathlib import Path

from rag.source_section import SourceSection

_HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


def parse(path: str | Path, base_dir: str | Path = ".") -> list[SourceSection]:
    """Parse a Markdown file into heading-aware SourceSections."""
    path = Path(path)
    base_dir = Path(base_dir)

    try:
        relative = path.relative_to(base_dir)
    except ValueError:
        relative = path

    source = str(relative).replace("\\", "/")

    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        content = path.read_text(encoding="utf-8", errors="replace")

    return _split_markdown(content, source, path)


def _find_headings_outside_fences(body: str) -> list[tuple[int, int, str]]:
    """Return (char_offset, heading_level, heading_title) skipping fenced code blocks."""
    headings: list[tuple[int, int, str]] = []
    fence_char: str | None = None
    fence_len = 0
    offset = 0

    for raw_line in body.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if fence_char is None:
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and line[fence_match.end():].strip() == "":
                fence_char = None
                fence_len = 0
        elif fence_char is None:
            heading_match = _HEADING_LINE_RE.match(line)
            if heading_match:
                headings.append((offset, len(heading_match.group(1)), heading_match.group(2).strip()))
        offset += len(raw_line)

    return headings


def _split_markdown(content: str, source: str, path: Path) -> list[SourceSection]:
    """Split Markdown content into sections by headings outside code fences."""
    from obsidian.parser import split_frontmatter, extract_title

    frontmatter, body = split_frontmatter(content)
    doc_title = extract_title(body, str(path), frontmatter)
    tags = frontmatter.get("tags", [])
    if isinstance(tags, str):
        tags = [tags]
    course = frontmatter.get("course")

    headings = _find_headings_outside_fences(body)

    if not headings:
        text = body.strip()
        if text:
            return [SourceSection(
                source=source,
                doc_title=doc_title,
                unit_type="paragraph",
                unit_range="",
                heading_path=[],
                text=text,
                metadata={
                    "file_type": "md",
                    "tags": tags,
                    "course": course,
                },
            )]
        return []

    sections: list[SourceSection] = []

    # Preserve preamble content appearing before the first heading.
    preamble = body[:headings[0][0]].strip()
    if preamble:
        sections.append(SourceSection(
            source=source,
            doc_title=doc_title,
            unit_type="paragraph",
            unit_range="",
            heading_path=[],
            text=preamble,
            metadata={
                "file_type": "md",
                "heading_level": 0,
                "tags": tags,
                "course": course,
            },
        ))

    heading_stack: list[tuple[int, str]] = []

    for i, (pos, level, title) in enumerate(headings):
        while heading_stack and heading_stack[-1][0] >= level:
            heading_stack.pop()
        heading_stack.append((level, title))

        end_pos = headings[i + 1][0] if i + 1 < len(headings) else len(body)
        section_text = body[pos:end_pos].strip()

        first_newline = section_text.find("\n")
        if first_newline > 0:
            section_text = section_text[first_newline:].strip()
        else:
            section_text = ""

        if not section_text:
            continue

        heading_path = [h[1] for h in heading_stack]

        sections.append(SourceSection(
            source=source,
            doc_title=doc_title,
            unit_type="heading",
            unit_range="",
            heading_path=heading_path,
            text=section_text,
            metadata={
                "file_type": "md",
                "heading_level": level,
                "tags": tags,
                "course": course,
            },
        ))

    return sections


def parse_txt(path: str | Path, base_dir: str | Path = ".") -> list[SourceSection]:
    """Parse a plain text file into paragraph-based SourceSections."""
    path = Path(path)
    base_dir = Path(base_dir)

    try:
        relative = path.relative_to(base_dir)
    except ValueError:
        relative = path

    source = str(relative).replace("\\", "/")
    doc_title = path.stem

    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        content = path.read_text(encoding="utf-8", errors="replace")

    paragraphs = re.split(r"\n\s*\n", content)
    paragraphs = [p.strip() for p in paragraphs if p.strip()]

    if not paragraphs:
        return []

    sections: list[SourceSection] = []
    buffer = []
    for para in paragraphs:
        buffer.append(para)
        if len("\n\n".join(buffer)) >= 800:
            sections.append(SourceSection(
                source=source,
                doc_title=doc_title,
                unit_type="paragraph",
                unit_range="",
                heading_path=[],
                text="\n\n".join(buffer),
                metadata={"file_type": "txt"},
            ))
            buffer = []

    if buffer:
        sections.append(SourceSection(
            source=source,
            doc_title=doc_title,
            unit_type="paragraph",
            unit_range="",
            heading_path=[],
            text="\n\n".join(buffer),
            metadata={"file_type": "txt"},
        ))

    return sections
