"""PPTX parser — slide-aware section splitting.

Uses python-pptx for slide extraction.
Extracts title, bullet text, tables, grouped shapes, speaker notes, and image counts.
Merges 1-3 slides per section while preserving real slide counts.
"""

from __future__ import annotations

from pathlib import Path

from rag.source_section import SourceSection


def parse(path: str | Path, base_dir: str | Path = ".") -> list[SourceSection]:
    """Parse a PPTX file into slide-aware SourceSections."""
    path = Path(path)
    base_dir = Path(base_dir)

    try:
        relative = path.relative_to(base_dir)
    except ValueError:
        relative = path

    source = str(relative).replace("\\", "/")
    doc_title = path.stem

    try:
        from pptx import Presentation
    except ImportError as error:
        raise RuntimeError("python-pptx is required to parse PPTX files") from error

    try:
        prs = Presentation(str(path))
    except Exception as error:
        raise ValueError(f"cannot parse PPTX file: {path.name}") from error

    slides: list[dict] = []
    for i, slide in enumerate(prs.slides):
        slide_data = _extract_slide(slide, i + 1)
        slides.append(slide_data)

    if not slides:
        return []

    return _group_slides(slides, source, doc_title)


def _is_picture_shape(shape) -> bool:
    try:
        if shape.shape_type is not None and (
            str(shape.shape_type) == "PICTURE (13)" or int(shape.shape_type) == 13
        ):
            return True
    except Exception:
        pass
    try:
        if getattr(shape, "image", None) is not None:
            return True
    except Exception:
        pass
    return False


def _table_text(table) -> str:
    rows: list[str] = []
    for row in table.rows:
        cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
        if any(cells):
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def _walk_shapes(shapes, state: dict) -> None:
    """Recursively extract text, tables, and image counts from shapes (including GROUP)."""
    for shape in shapes:
        # Recursively descend into grouped shapes first.
        sub_shapes = None
        try:
            if shape.shape_type is not None and (
                str(shape.shape_type) == "GROUP (6)" or int(shape.shape_type) == 6
            ):
                sub_shapes = shape.shapes
        except Exception:
            sub_shapes = None
        if sub_shapes is not None:
            _walk_shapes(sub_shapes, state)
            continue

        if _is_picture_shape(shape):
            state["image_count"] += 1

        try:
            if getattr(shape, "has_table", False):
                table_str = _table_text(shape.table)
                if table_str:
                    state["body_parts"].append(table_str)
                    state["table_count"] += 1
                continue
        except Exception:
            pass

        try:
            has_tf = bool(getattr(shape, "has_text_frame", False))
        except Exception:
            has_tf = False
        if has_tf:
            for para in shape.text_frame.paragraphs:
                text = para.text.strip()
                if not text:
                    continue
                is_title = False
                try:
                    is_title = (
                        not state["title"]
                        and shape.shape_type is not None
                        and hasattr(shape, "placeholder_format")
                        and shape.placeholder_format is not None
                        and shape.placeholder_format.idx == 0
                    )
                except Exception:
                    is_title = False
                if is_title:
                    state["title"] = text
                else:
                    state["body_parts"].append(text)


def _extract_slide(slide, slide_num: int) -> dict:
    """Extract text, table, speaker notes, and image statistics from one slide."""
    state: dict = {
        "title": "",
        "body_parts": [],
        "image_count": 0,
        "table_count": 0,
    }
    _walk_shapes(slide.shapes, state)

    notes = ""
    try:
        ns = slide.notes_slide
        if ns and ns.notes_text_frame:
            notes = ns.notes_text_frame.text.strip()
    except Exception:
        pass

    body = "\n".join(state["body_parts"])
    if notes:
        body = f"{body}\n\n[Notes: {notes}]" if body else f"[Notes: {notes}]"

    return {
        "slide_num": slide_num,
        "title": state["title"],
        "text": body,
        "image_count": state["image_count"],
        "table_count": state["table_count"],
        "has_text": bool(state["title"] or state["body_parts"] or notes),
    }


def _group_slides(
    slides: list[dict], source: str, doc_title: str, max_slides: int = 3
) -> list[SourceSection]:
    """Group slides into sections for better chunk context."""
    sections: list[SourceSection] = []
    buffer: list[dict] = []

    for slide in slides:
        buffer.append(slide)
        if len(buffer) >= max_slides:
            sections.append(_make_section(buffer, source, doc_title))
            buffer = []

    if buffer:
        sections.append(_make_section(buffer, source, doc_title))

    return sections


def _make_section(slides: list[dict], source: str, doc_title: str) -> SourceSection:
    """Create a SourceSection from a group of slides."""
    first = slides[0]
    last = slides[-1]

    parts = []
    for s in slides:
        if s["title"]:
            parts.append(f"## {s['title']}")
        if s["text"]:
            parts.append(s["text"])

    heading_path = [first["title"]] if first["title"] else []

    return SourceSection(
        source=source,
        doc_title=doc_title,
        unit_type="slide",
        unit_range=f"slide {first['slide_num']}-{last['slide_num']}",
        heading_path=heading_path,
        text="\n\n".join(parts),
        metadata={
            "file_type": "pptx",
            "slide_start": first["slide_num"],
            "slide_end": last["slide_num"],
            "slide_count": len(slides),
            "image_count": sum(s["image_count"] for s in slides),
            "table_count": sum(s["table_count"] for s in slides),
            "empty_slides": sum(0 if s["has_text"] else 1 for s in slides),
        },
    )
