"""Document extraction report — visible evidence of what a parser produced.

Every document that enters the RAG index carries one extraction report so the
Library can show "this PDF has 3 scanned pages" instead of silently dropping
content. The report is the single source of truth for P5G.0 extraction status;
it lives in SQLite alongside the document record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from rag.source_section import SourceSection

ExtractionStatus = Literal["complete", "partial", "empty", "error"]


@dataclass
class ExtractionReport:
    """Parsed-output summary for one document.

    ``total_units`` counts the structural units the format defines:
    pages for PDF, slides for PPTX, heading/paragraph groups for DOCX / MD / TXT.
    ``extracted_units`` counts units that actually yielded searchable text.
    """

    file_type: str
    parser: str
    status: ExtractionStatus
    total_units: int = 0
    extracted_units: int = 0
    empty_units: int = 0
    extracted_characters: int = 0
    image_count: int = 0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "file_type": self.file_type,
            "parser": self.parser,
            "status": self.status,
            "total_units": self.total_units,
            "extracted_units": self.extracted_units,
            "empty_units": self.empty_units,
            "extracted_characters": self.extracted_characters,
            "image_count": self.image_count,
            "warnings": list(self.warnings),
        }


def unit_kind_for(file_type: str) -> str:
    """Structural unit label per format (used for counts and messages)."""
    return {
        "pdf": "page",
        "pptx": "slide",
        "docx": "heading section",
        "md": "section",
        "txt": "paragraph group",
    }.get(file_type, "unit")


def _section_unit_span(section: SourceSection, unit_key: str) -> int:
    meta = section.metadata or {}
    if unit_key == "page":
        explicit = meta.get("page_count")
        if explicit is not None:
            return max(1, int(explicit))
        start = meta.get("page_start")
        end = meta.get("page_end")
        if start is not None and end is not None and int(end) >= int(start):
            return int(end) - int(start) + 1
    elif unit_key == "slide":
        explicit = meta.get("slide_count")
        if explicit is not None:
            return max(1, int(explicit))
        start = meta.get("slide_start")
        end = meta.get("slide_end")
        if start is not None and end is not None and int(end) >= int(start):
            return int(end) - int(start) + 1
    return 1


def build_report(
    file_type: str,
    parser: str,
    sections: list[SourceSection],
    *,
    image_count: int = 0,
    error: str | None = None,
) -> ExtractionReport:
    """Derive an extraction report from parsed sections.

    ``error`` is set when the parser raised before producing sections; the
    report then carries status ``error`` and a ``parser_error`` warning.
    """
    if error is not None:
        return ExtractionReport(
            file_type=file_type,
            parser=parser,
            status="error",
            warnings=["parser_error"],
        )

    unit_key = unit_kind_for(file_type)
    total_units = 0
    extracted_units = 0
    chars = 0
    reported_images = 0
    warnings: list[str] = []
    scanned_pages = 0
    slides_without_text = 0

    for section in sections:
        span = _section_unit_span(section, unit_key)
        total_units += span
        text = section.text or ""
        has_text = bool(text.strip())
        if has_text:
            chars += len(text)
        reported_images += int(section.metadata.get("image_count") or 0)

        if unit_key == "page":
            needs_ocr = bool(section.metadata.get("needs_ocr"))
            if needs_ocr:
                scanned_pages += span
            elif has_text:
                extracted_units += span
        elif unit_key == "slide":
            empty_in_section = int(
                section.metadata.get("empty_slides")
                if section.metadata.get("empty_slides") is not None
                else (0 if has_text else span)
            )
            empty_in_section = max(0, min(span, empty_in_section))
            slides_without_text += empty_in_section
            extracted_units += max(0, span - empty_in_section)
        else:
            if has_text:
                extracted_units += span

    effective_images = reported_images if sections else image_count
    avg_chars_per_unit = chars / max(1, total_units)
    image_heavy_low_text = (
        file_type in {"pdf", "pptx", "docx"}
        and effective_images >= 3
        and avg_chars_per_unit < 80
    )

    if scanned_pages:
        warnings.append("scanned_or_empty_pages")
    if slides_without_text:
        warnings.append("slides_without_text")
    if effective_images and (not chars or scanned_pages > 0 or slides_without_text > 0 or image_heavy_low_text):
        warnings.append("images_not_recognized")
    if image_heavy_low_text and chars > 0:
        warnings.append("low_text_image_heavy")
    if not chars:
        warnings.append("no_searchable_text")

    if total_units == 0 or (extracted_units == 0 and not chars):
        status: ExtractionStatus = "empty"
    elif extracted_units == 0 and scanned_pages > 0:
        # Pages had only header/page-number noise + images (all marked needs_ocr).
        status = "partial"
    elif extracted_units == total_units and not image_heavy_low_text and scanned_pages == 0 and slides_without_text == 0:
        status = "complete"
    else:
        status = "partial"

    return ExtractionReport(
        file_type=file_type,
        parser=parser,
        status=status,
        total_units=total_units,
        extracted_units=extracted_units,
        empty_units=max(0, total_units - extracted_units),
        extracted_characters=chars,
        image_count=effective_images,
        warnings=sorted(set(warnings)),
    )


def error_report(file_type: str, parser: str) -> ExtractionReport:
    return ExtractionReport(
        file_type=file_type,
        parser=parser,
        status="error",
        warnings=["parser_error"],
    )
