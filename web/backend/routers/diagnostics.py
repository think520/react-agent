"""Redacted diagnostic ZIP export endpoint (W5-RC-01).

Standalone FastAPI APIRouter — mount in `web/backend/app.py` with:
    app.include_router(diagnostics.router)
"""

from __future__ import annotations

import io
from typing import Iterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from service.diagnostics_service import DiagnosticsService

router = APIRouter(prefix="/api/diagnostics", tags=["diagnostics"])

_CHUNK_SIZE = 65536


def _iter_bytes(data: bytes, chunk_size: int = _CHUNK_SIZE) -> Iterator[bytes]:
    stream = io.BytesIO(data)
    while True:
        chunk = stream.read(chunk_size)
        if not chunk:
            break
        yield chunk


@router.get("/bundle")
def download_diagnostics_bundle() -> StreamingResponse:
    """Stream a redacted diagnostic ZIP archive (zero secrets, zero user documents)."""
    zip_bytes, filename = DiagnosticsService().build_bundle_bytes()
    return StreamingResponse(
        _iter_bytes(zip_bytes),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "Content-Length": str(len(zip_bytes)),
        },
    )
