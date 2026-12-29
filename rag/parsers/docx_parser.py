"""DOCX parser — heading-style-aware section splitting.

Uses python-docx for document parsing.
Reads Heading 1/2/3 styles as section boundaries, preserves tables in document
order, and extracts text inside Word textboxes (w:txbxContent).
"""

from __future__ import annotations

from pathlib import Path

from rag.source_section import SourceSection


def parse(path: str | Path, base_dir: str | Path = ".") -> list[SourceSection]:
    """Parse a DOCX file into heading-style-aware SourceSections."""
    path = Path(path)
    base_dir = Path(base_dir)

    try:
        relative = path.relative_to(base_dir)
    except ValueError:
        relative = path

    source = str(relative).replace("\\", "/")
    doc_title = path.stem

    try:
        from docx import Document
    except ImportError as error:
        raise RuntimeError("python-docx is required to parse DOCX files") from error

    try:
        doc = Document(str(path))
    except Exception as error:
        raise ValueError(f"cannot parse DOCX file: {path.name}") from error

    from docx.table import Table

    sections: list[SourceSection] = []
    heading_stack: list[tuple[int, str]] = []  # (level, title)
    current_text: list[str] = []
    current_heading_path: list[str] = []
    current_image_count = 0
    current_table_count = 0

    def _flush():
        nonlocal current_text, current_image_count, current_table_count
        text = "\n".join(current_text).strip()
        if text or current_image_count:
            sections.append(SourceSection(
                source=source,
                doc_title=doc_title,
                unit_type="heading",
                unit_range="",
                heading_path=list(current_heading_path),
                text=text,
                metadata={
                    "file_type": "docx",
                    "heading_level": heading_stack[-1][0] if heading_stack else 0,
                    "image_count": current_image_count,
                    "table_count": current_table_count,
                },
            ))
        current_text = []
        current_image_count = 0
        current_table_count = 0

    for block in _iter_blocks(doc):
        if isinstance(block, Table):
            table_text = _table_text(block)
            if table_text:
                current_text.append(table_text)
                current_table_count += 1
            continue

        para = block
        style_name = para.style.name if para.style else ""
        heading_level = _get_heading_level(style_name)

        if heading_level > 0:
            _flush()
            title = para.text.strip()
            if not title:
                continue

            while heading_stack and heading_stack[-1][0] >= heading_level:
                heading_stack.pop()
            heading_stack.append((heading_level, title))
            current_heading_path = [h[1] for h in heading_stack]
        else:
            current_image_count += _para_image_count(para)
            text = _extract_paragraph_text_with_math(para)
            if text:
                current_text.append(text)
            for box_line in _para_textbox_lines(para):
                if box_line and box_line != text:
                    current_text.append(box_line)

    _flush()
    return sections


def _iter_blocks(doc):
    """Yield paragraphs and tables in document order."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            yield Paragraph(child, doc)
        elif child.tag.endswith("}tbl"):
            yield Table(child, doc)


def _table_text(table) -> str:
    """Render a Word table as a valid GitHub Flavored Markdown table."""
    raw_rows: list[list[str]] = []
    for row in table.rows:
        cells = [
            cell.text.strip().replace("\n", " ").replace("|", r"\|")
            for cell in row.cells
        ]
        if any(cells):
            raw_rows.append(cells)
    if not raw_rows:
        return ""
    col_count = max(len(r) for r in raw_rows)
    padded = [r + [""] * (col_count - len(r)) for r in raw_rows]
    lines = ["| " + " | ".join(padded[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(col_count)) + " |")
    for row in padded[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _local_tag(el) -> str:
    tag = str(getattr(el, "tag", ""))
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _extract_paragraph_text_with_math(paragraph) -> str:
    """Extract paragraph text while converting OOXML ``<m:oMath>`` to LaTeX."""
    el = getattr(paragraph, "_element", None)
    if el is None:
        return paragraph.text.strip()
    has_math = any(_local_tag(node) in ("oMath", "oMathPara") for node in el.iter())
    if not has_math:
        return paragraph.text.strip()

    parts: list[str] = []

    def _walk(node) -> None:
        tag = _local_tag(node)
        if tag == "oMathPara":
            inner = " ".join(
                _omath_to_latex(child).strip()
                for child in node
                if _local_tag(child) == "oMath"
            ).strip()
            if inner:
                parts.append(f"$${inner}$$")
            return
        if tag == "oMath":
            latex = _omath_to_latex(node).strip()
            if latex:
                parts.append(f"${latex}$")
            return
        if tag == "t" and str(getattr(node, "tag", "")).endswith("}t"):
            if node.text:
                parts.append(node.text)
            return
        if tag == "tab":
            parts.append("\t")
            return
        if tag == "br":
            parts.append("\n")
            return
        # Avoid recursing into fallback textboxes already handled separately
        if tag == "txbxContent":
            return
        for child in node:
            _walk(child)

    _walk(el)
    return "".join(parts).strip()


def _omath_to_latex(node) -> str:
    """Best-effort recursive OOXML math (m:oMath) to LaTeX converter."""
    def _children_by_tag(parent, local_name: str) -> list:
        return [c for c in parent if _local_tag(c) == local_name]

    def _convert(el) -> str:
        tag = _local_tag(el)
        if tag == "t":
            return el.text or ""
        if tag == "f":
            num = "".join(_convert(c) for c in _children_by_tag(el, "num"))
            den = "".join(_convert(c) for c in _children_by_tag(el, "den"))
            return rf"\frac{{{num}}}{{{den}}}"
        if tag == "sSup":
            base = "".join(_convert(c) for c in _children_by_tag(el, "e"))
            sup = "".join(_convert(c) for c in _children_by_tag(el, "sup"))
            return f"{base}^{{{sup}}}"
        if tag == "sSub":
            base = "".join(_convert(c) for c in _children_by_tag(el, "e"))
            sub = "".join(_convert(c) for c in _children_by_tag(el, "sub"))
            return f"{base}_{{{sub}}}"
        if tag == "sSubSup":
            base = "".join(_convert(c) for c in _children_by_tag(el, "e"))
            sub = "".join(_convert(c) for c in _children_by_tag(el, "sub"))
            sup = "".join(_convert(c) for c in _children_by_tag(el, "sup"))
            return f"{base}_{{{sub}}}^{{{sup}}}"
        if tag == "rad":
            deg = "".join(_convert(c) for c in _children_by_tag(el, "deg")).strip()
            body = "".join(_convert(c) for c in _children_by_tag(el, "e"))
            return rf"\sqrt[{deg}]{{{body}}}" if deg else rf"\sqrt{{{body}}}"
        if tag == "nary":
            op = r"\int"
            for pr in _children_by_tag(el, "naryPr"):
                for chr_el in _children_by_tag(pr, "chr"):
                    val = ""
                    for k, v in chr_el.attrib.items():
                        if k.endswith("}val") or k == "val":
                            val = v
                            break
                    if val == "∑":
                        op = r"\sum"
                    elif val == "∏":
                        op = r"\prod"
                    elif val == "∫":
                        op = r"\int"
                    elif val:
                        op = val
            sub = "".join(_convert(c) for c in _children_by_tag(el, "sub")).strip()
            sup = "".join(_convert(c) for c in _children_by_tag(el, "sup")).strip()
            body = "".join(_convert(c) for c in _children_by_tag(el, "e"))
            limits = ""
            if sub:
                limits += f"_{{{sub}}}"
            if sup:
                limits += f"^{{{sup}}}"
            return f"{op}{limits} {body}".strip()
        if tag == "d":
            beg_chr, end_chr = "(", ")"
            for pr in _children_by_tag(el, "dPr"):
                for bc in _children_by_tag(pr, "begChr"):
                    for k, v in bc.attrib.items():
                        if k.endswith("}val") or k == "val":
                            beg_chr = v
                for ec in _children_by_tag(pr, "endChr"):
                    for k, v in ec.attrib.items():
                        if k.endswith("}val") or k == "val":
                            end_chr = v
            body = ", ".join(_convert(c) for c in _children_by_tag(el, "e"))
            return f"{beg_chr}{body}{end_chr}"
        if tag == "bar":
            body = "".join(_convert(c) for c in _children_by_tag(el, "e"))
            return rf"\bar{{{body}}}"
        if tag == "acc":
            body = "".join(_convert(c) for c in _children_by_tag(el, "e"))
            return rf"\hat{{{body}}}"
        if tag == "m":
            rows = []
            for mr in _children_by_tag(el, "mr"):
                cells = ["".join(_convert(c) for c in _children_by_tag(me, "e") or [me]) for me in _children_by_tag(mr, "e")]
                rows.append(" & ".join(cells))
            return r"\begin{matrix} " + r" \\ ".join(rows) + r" \end{matrix}"
        if tag in ("rPr", "oMathPr", "ctrlPr", "fPr", "radPr", "sSupPr", "sSubPr", "sSubSupPr"):
            return ""
        return "".join(_convert(c) for c in el)

    return _convert(node)


def _para_textbox_lines(paragraph) -> list[str]:
    """Extract paragraph text from Word textboxes (w:txbxContent), skipping AlternateContent Fallbacks."""
    try:
        from docx.oxml.ns import qn

        txbx_tag = qn("w:txbxContent")
        p_tag = qn("w:p")
        t_tag = qn("w:t")
        lines: list[str] = []
        seen: set[str] = set()

        def _walk(node) -> None:
            tag = str(getattr(node, "tag", ""))
            # Word duplicates shapes inside mc:AlternateContent (Choice + Fallback).
            if tag.endswith("}AlternateContent"):
                choices = [child for child in node if str(getattr(child, "tag", "")).endswith("}Choice")]
                targets = choices if choices else list(node)
                for child in targets:
                    _walk(child)
                return
            if tag == txbx_tag:
                for p_el in node.findall(".//" + p_tag):
                    joined = "".join(t.text or "" for t in p_el.findall(".//" + t_tag)).strip()
                    if joined and joined not in seen:
                        seen.add(joined)
                        lines.append(joined)
                return
            for child in node:
                _walk(child)

        _walk(paragraph._element)
        return lines
    except Exception:
        return []


def _para_image_count(paragraph) -> int:
    """Count images inside one paragraph (inline drawings / legacy pict)."""
    try:
        from docx.oxml.ns import qn
        element = paragraph._element
        drawings = element.findall(".//" + qn("w:drawing"))
        picts = element.findall(".//" + qn("w:pict"))
        return len(drawings) + len(picts)
    except Exception:
        return 0


def _get_heading_level(style_name: str) -> int:
    """Extract heading level from Word style name. Returns 0 if not a heading."""
    style_lower = style_name.lower()

    for level in range(1, 10):
        if style_lower == f"heading {level}":
            return level

    heading_map = {
        "标题 1": 1, "标题 2": 2, "标题 3": 3,
        "标题 4": 4, "标题 5": 5, "标题 6": 6,
    }
    for name, level in heading_map.items():
        if name in style_name:
            return level

    return 0
