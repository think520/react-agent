"""Memory endpoints."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from service.memory_service import MemoryService
from service.note_import_service import (
    MAX_NOTE_CONTENT_LENGTH,
    list_note_import_capabilities,
    polish_note_with_optional_vision,
    transcribe_note_files,
)
from web.backend.deps import (
    get_config,
    get_library_runtime_context,
    get_preferences,
    get_request_workspace,
    get_runtime_context,
    get_workspace,
)
from web.backend.errors import APIError, unwrap_service_result

router = APIRouter()


class KnowledgeCreateRequest(BaseModel):
    scope: str
    kind: str
    title: str = Field(..., min_length=1, max_length=120)
    content: str = Field(..., min_length=1, max_length=MAX_NOTE_CONTENT_LENGTH)
    pinned: bool = False
    evidence: list[dict] = Field(default_factory=list, max_length=50)
    references: list[dict] = Field(default_factory=list, max_length=50)
    assets: list[dict] = Field(default_factory=list, max_length=12)


class KnowledgeUpdateRequest(BaseModel):
    revision: int = Field(..., ge=1)
    patch: dict


class CandidateResolutionRequest(BaseModel):
    edits: dict = Field(default_factory=dict)


class ReadingProgressRequest(BaseModel):
    progress: int = Field(default=0, ge=0, le=100)
    opened: bool = False


class LegacyImportRequest(BaseModel):
    selections: list[dict[str, str]] = Field(default_factory=list, max_length=200)


class ConsolidateRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)


class NoteFormulaPolishRequest(BaseModel):
    markdown: str = Field(..., min_length=1, max_length=MAX_NOTE_CONTENT_LENGTH + 5000)
    provider: str | None = None
    asset_ids: list[str] = Field(default_factory=list, max_length=12)
    scope: str = Field(default="library", pattern="^(library|global)$")


def _service(request: Request) -> MemoryService:
    return MemoryService(get_request_workspace(request), legacy_workspace=get_workspace())


def _unwrap(result: dict):
    return unwrap_service_result(result)


def _require_memory_write_enabled() -> None:
    config = get_config()
    preferences = get_preferences(config)
    if not (
        config.get("memory", {}).get("enabled", True)
        and preferences.get("memory", {}).get("enabled", True)
    ):
        raise APIError(409, "memory_disabled", "Learning memory is disabled. Enable it before saving personal knowledge.")


@router.get("/overview")
def overview(request: Request) -> dict:
    return _unwrap(_service(request).overview())


@router.get("/knowledge")
def list_knowledge(request: Request, scope: str = "all", query: str = "", kind: str | None = None, limit: int = 100) -> dict:
    return _unwrap(_service(request).list_knowledge(scope=scope, query=query, kind=kind, limit=limit))


@router.get("/knowledge/by-document/{document_id}")
def list_knowledge_by_document(document_id: str, request: Request, limit: int = 50) -> dict:
    return _unwrap(_service(request).list_knowledge_by_document(document_id, limit=limit))


@router.post("/knowledge")
def create_knowledge(body: KnowledgeCreateRequest, request: Request) -> dict:
    return _unwrap(_service(request).create_knowledge(**body.model_dump()))


@router.patch("/knowledge/{item_id}")
def update_knowledge(item_id: str, body: KnowledgeUpdateRequest, request: Request) -> dict:
    return _unwrap(_service(request).update_knowledge(item_id, body.revision, body.patch))


@router.delete("/knowledge/{item_id}")
def delete_knowledge(item_id: str, request: Request) -> dict:
    return _unwrap(_service(request).delete_knowledge(item_id))


@router.get("/candidates")
def list_candidates(request: Request, status: str = "pending", scope: str = "all", limit: int = 100) -> dict:
    return _unwrap(_service(request).list_candidates(status=status, scope=scope, limit=limit))


@router.post("/candidates/{candidate_id}/confirm")
def confirm_candidate(candidate_id: str, body: CandidateResolutionRequest, request: Request) -> dict:
    _require_memory_write_enabled()
    return _unwrap(_service(request).confirm_candidate(candidate_id, body.edits))


@router.post("/candidates/{candidate_id}/reject")
def reject_candidate(candidate_id: str, request: Request) -> dict:
    return _unwrap(_service(request).reject_candidate(candidate_id))


@router.get("/events")
def list_events(request: Request, limit: int = 100, event_type: str | None = None) -> dict:
    return _unwrap(_service(request).list_events(limit=limit, event_type=event_type))


@router.put("/reading-progress/{document_id}")
def reading_progress(document_id: str, body: ReadingProgressRequest, request: Request) -> dict:
    return _unwrap(_service(request).update_reading_progress(document_id, body.progress, opened=body.opened))


@router.get("/legacy/preview")
def legacy_preview(request: Request) -> dict:
    return _unwrap(_service(request).legacy_preview())


@router.post("/legacy/import")
def legacy_import(body: LegacyImportRequest, request: Request) -> dict:
    _require_memory_write_enabled()
    return _unwrap(_service(request).import_legacy(body.selections))


@router.get("/export", response_class=PlainTextResponse)
def export_knowledge(request: Request, scope: str = "all") -> PlainTextResponse:
    result = _unwrap(_service(request).export_knowledge(scope=scope))
    return PlainTextResponse(
        result["content"],
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="bobodan-personal-knowledge.md"'},
    )


@router.post("/consolidate")
def consolidate(body: ConsolidateRequest, request: Request) -> dict:
    from service.memory_consolidation import MemoryConsolidationService
    _require_memory_write_enabled()
    return _unwrap(MemoryConsolidationService(
        get_request_workspace(request), legacy_workspace=get_workspace(),
    ).consolidate_now(session_id=body.session_id))


@router.get("/knowledge/{item_id}/export", response_class=PlainTextResponse)
def export_single_knowledge(item_id: str, request: Request) -> PlainTextResponse:
    result = _unwrap(_service(request).export_single_knowledge(item_id))
    filename = str(result.get("filename") or "bobodan-note.md")
    ascii_fallback = "bobodan-note.md"
    encoded_name = quote(filename)
    return PlainTextResponse(
        result["content"],
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded_name}'
            ),
        },
    )


@router.get("/note-assets/{asset_id}/raw")
def read_note_asset_raw(asset_id: str, request: Request, scope: str = "library") -> Response:
    result = unwrap_service_result(
        _service(request).read_note_asset(asset_id, scope=scope),
        status_code=404,
        code="note_asset_not_found",
    )
    return Response(
        content=result["content"],
        media_type=result["mime_type"],
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.delete("/note-assets/{asset_id}")
def delete_note_asset(asset_id: str, request: Request, scope: str = "library") -> dict:
    return _unwrap(_service(request).delete_note_asset(asset_id, scope=scope))


@router.get("/notes/import-capabilities")
def note_import_capabilities() -> dict:
    config = get_config()
    preferences = get_preferences(config)
    return list_note_import_capabilities(config, preferences)


@router.post("/notes/transcribe")
async def transcribe_notes(
    request: Request,
    files: list[UploadFile] = File(...),
    engine: str = Form(default="auto"),
    provider: str = Form(default=""),
    scope: str = Form(default="library"),
    confirmed: bool = Form(default=False),
) -> dict:
    config = get_config()
    preferences = get_preferences(config)
    workspace = get_request_workspace(request)
    runtime = get_runtime_context() if workspace == get_workspace() else get_library_runtime_context(workspace)
    memory_service = _service(request)

    uploaded: list[tuple[str, bytes, str]] = []
    for upload in files:
        content = await upload.read()
        uploaded.append((upload.filename or "handwriting.png", content, upload.content_type or ""))

    result = await run_in_threadpool(
        transcribe_note_files,
        uploaded,
        engine=engine,
        provider_ref=provider or None,
        scope=scope,
        confirmed=confirmed,
        config=config,
        preferences=preferences,
        runtime=runtime,
        memory_service=memory_service,
    )
    if not result.get("ok"):
        code = str(result.get("code") or "note_transcribe_failed")
        status_map = {
            "note_import_confirmation_required": 400,
            "empty_upload": 400,
            "empty_file": 400,
            "mixed_file_types": 400,
            "too_many_pdfs": 400,
            "too_many_images": 400,
            "unsupported_file_type": 415,
            "file_too_large": 413,
            "vision_not_supported_for_pdf": 400,
            "vision_not_configured": 409,
            "ocr_not_configured": 409,
            "no_recognition_engine": 409,
            "provider_unavailable": 409,
        }
        raise APIError(status_map.get(code, 502), code, str(result.get("error") or "手写笔记识别失败。"))
    return result


@router.post("/notes/polish-formula")
async def polish_note_formula(body: NoteFormulaPolishRequest, request: Request) -> dict:
    """Fix OCR typos and KaTeX/LaTeX formula syntax, using original handwriting photos when available."""
    config = get_config()
    workspace = get_request_workspace(request)
    preferences = get_preferences(config)
    runtime = get_runtime_context() if workspace == get_workspace() else get_library_runtime_context(workspace)
    memory_service = _service(request)
    result = await run_in_threadpool(
        polish_note_with_optional_vision,
        body.markdown,
        asset_ids=body.asset_ids,
        scope=body.scope,
        provider_ref=body.provider,
        config=config,
        preferences=preferences,
        runtime=runtime,
        memory_service=memory_service,
    )
    if not result.get("ok"):
        code = str(result.get("code") or "note_polish_failed")
        status_code = 409 if code == "provider_unavailable" else 502
        raise APIError(status_code, code, str(result.get("error") or "公式排版修正暂时不可用。"))
    return result
