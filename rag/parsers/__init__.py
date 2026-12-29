"""Multi-format document parsers.

Each parser converts a file into a list of SourceSection objects.
The chunker_v2 then converts sections into TextChunk objects.

All four parsers are imported statically so PyInstaller frozen binaries always
collect every parser module and its dependencies.
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

from rag.parsers import docx_parser, markdown_parser, pdf_parser, pptx_parser
from rag.parsers.report import ExtractionReport, build_report, error_report
from rag.source_section import SourceSection

# Supported extensions → statically imported parser module
_PARSER_MODULES: dict[str, ModuleType] = {
    ".md": markdown_parser,
    ".txt": markdown_parser,  # TXT uses paragraph fallback
    ".pdf": pdf_parser,
    ".docx": docx_parser,
    ".pptx": pptx_parser,
}

# Module names retained for ExtractionReport.parser compatibility
_PARSERS: dict[str, str] = {
    ext: mod.__name__ for ext, mod in _PARSER_MODULES.items()
}


def parse_document(
    path: str | Path, base_dir: str | Path = "."
) -> tuple[list[SourceSection], ExtractionReport]:
    """Parse a document into SourceSection objects plus an extraction report.

    Dispatches to the appropriate parser based on file extension. The report
    records what the parser actually produced (P5G.0 extraction status), so
    the caller can distinguish "empty PDF" from "unsupported file" from
    "parser crashed".
    """
    path = Path(path)
    ext = path.suffix.lower()
    file_type = ext.lstrip(".") or "unknown"
    mod = _PARSER_MODULES.get(ext)
    parser_name = _PARSERS.get(ext, "unknown")

    if mod is None:
        return [], ExtractionReport(
            file_type=file_type,
            parser=parser_name,
            status="error",
            warnings=["parser_error"],
        )

    try:
        sections = mod.parse(path, base_dir)
        return sections, build_report(file_type, parser_name, sections)
    except Exception:
        # Parsing failure → empty sections + error report (caller should log)
        return [], error_report(file_type, parser_name)


SUPPORTED_EXTENSIONS = set(_PARSER_MODULES.keys())
