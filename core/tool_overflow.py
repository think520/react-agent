"""Library-isolated disk overflow store for large tool outputs (adapted from Alma overflowStore.ts).

Prevents huge web/MCP tool responses from blowing up context while keeping the full
output readable in slices via `read_overflow_slice(archive_id, offset, limit)`.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from core.atomic_io import atomic_write_text
from knowledge.paths import knowledge_path

OVERFLOW_DIRNAME = "tool_overflow"
MAX_OVERFLOW_FILES = 200
MAX_OVERFLOW_TOTAL_BYTES = 50 * 1024 * 1024  # 50 MiB per library
_ARCHIVE_ID_RE = re.compile(r"^[a-f0-9]{16}$")

# Structured graph & skill tools keep exact instructions/relations intact rather than silent middle-dropping.
# Note: `rag_search` still honors the P0-9 hard 32k ceiling (spilling to overflow archive if ever exceeded).
EXACT_SAFETY_TOOLS = frozenset({
    "concept_map_query",
    "concept_map_status",
    "load_skill",
})


def _overflow_dir(workspace: str) -> Path:
    return Path(knowledge_path(str(Path(workspace).resolve()), OVERFLOW_DIRNAME))


def _prune_overflow_dir(directory: Path) -> None:
    if not directory.is_dir():
        return
    entries: list[tuple[float, int, Path]] = []
    total_bytes = 0
    for path in directory.glob("*.txt"):
        try:
            stat = path.stat()
            entries.append((stat.st_mtime, stat.st_size, path))
            total_bytes += stat.st_size
        except OSError:
            continue
    if len(entries) <= MAX_OVERFLOW_FILES and total_bytes <= MAX_OVERFLOW_TOTAL_BYTES:
        return
    entries.sort(key=lambda item: item[0])  # oldest first
    while entries and (len(entries) > MAX_OVERFLOW_FILES or total_bytes > MAX_OVERFLOW_TOTAL_BYTES):
        _mtime, size, target = entries.pop(0)
        try:
            target.unlink(missing_ok=True)
            total_bytes -= size
        except OSError:
            pass


def spill_tool_overflow(workspace: str, content: str) -> str:
    """Persist full overflow text under `<workspace>/.knowledge/tool_overflow/` and return its 16-hex id."""
    archive_id = hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()[:16]
    target_dir = _overflow_dir(workspace)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{archive_id}.txt"
    if not target.is_file():
        atomic_write_text(str(target), content)
    _prune_overflow_dir(target_dir)
    return archive_id


def read_tool_overflow_slice(
    workspace: str,
    archive_id: str,
    *,
    offset: int = 0,
    limit: int = 6000,
) -> tuple[str | None, int]:
    """Read `[offset : offset + limit]` from a persisted overflow archive. Returns `(slice_or_none, total_chars)`."""
    cleaned = (archive_id or "").strip().lower()
    if not _ARCHIVE_ID_RE.match(cleaned):
        return None, 0
    target = _overflow_dir(workspace) / f"{cleaned}.txt"
    if not target.is_file():
        return None, 0
    try:
        full = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, 0
    safe_offset = max(0, min(int(offset or 0), len(full)))
    safe_limit = max(200, min(int(limit or 6000), 16_000))
    return full[safe_offset : safe_offset + safe_limit], len(full)
