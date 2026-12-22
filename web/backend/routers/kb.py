"""Knowledge base and managed library endpoints."""

from __future__ import annotations

import threading
from typing import Literal

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from service.kb_service import KBService
from service.concept_service import ConceptService
from service.document_edit_service import DocumentEditService
from service.document_proposal_service import DocumentProposalService
from web.backend.deps import (
    get_preferences,
    get_config, get_library_runtime_context, get_request_workspace,
    get_runtime_context, get_workspace,
)
from web.backend.errors import APIError, unwrap_service_result
from web.backend.import_runs import ImportRegistry

router = APIRouter()

_MAX_UPLOAD_BYTES = 25 * 1024 * 1024

# E8：导入是一个可观察、可取消的运行（注册表在进程内，按 import_id 寻址）。
_import_registry = ImportRegistry()


def _import_registry_for_tests() -> ImportRegistry:
    """测试用：拿到同一个注册表，好在用例之间清空它。"""
    return _import_registry


class KBSyncRequest(BaseModel):
    vault_path: str
    course_dir: str | None = None
    mode: str = "incremental"


class KBSearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    course: str | None = None
    top_k: int = Field(default=5, ge=1, le=20)
    mode: str = "auto"


class WikiMaintenanceRequest(BaseModel):
    action: str


class WikiSemanticReviewRequest(BaseModel):
    provider: str | None = None


class WikiTaskRetryRequest(BaseModel):
    provider: str | None = None


class WikiPlanRequest(BaseModel):
    action: Literal["generate", "update"] = "generate"
    document_ids: list[str] = Field(default_factory=list, max_length=50)
    wiki_document_ids: list[str] = Field(default_factory=list, max_length=20)
    course: str | None = None
    instruction: str = Field(default="", max_length=1000)
    provider: str | None = None


class WikiPlanRecoveryRequest(BaseModel):
    strategy: Literal["keep_existing", "regenerate"]
    provider: str | None = None


class WikiRunRequest(BaseModel):
    action: Literal["generate", "update"] = "generate"
    scope_mode: Literal["uncovered", "smart_library", "selected_only", "course"] = "uncovered"
    document_ids: list[str] = Field(default_factory=list, max_length=500)
    course: str | None = None
    topic: str = Field(default="", max_length=500)
    instruction: str = Field(default="", max_length=1000)
    provider: str | None = None
    generation_mode: Literal["catalog", "standard", "deep"] = "standard"
    budget: dict[str, int] | None = None
    force_regenerate: bool = False


class WikiRunResumeRequest(BaseModel):
    provider: str | None = None
    additional_budget: dict[str, int] = Field(default_factory=dict)


class WikiPageCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    body: str = Field(..., min_length=1, max_length=60000)
    tags: list[str] = Field(default_factory=list, max_length=30)
    related: list[str] = Field(default_factory=list, max_length=50)


class WikiPageUpdateRequest(WikiPageCreateRequest):
    expected_revision: int = Field(..., ge=1)


class WikiRepairDraftRequest(BaseModel):
    provider: str | None = None


class DocumentOcrRequest(BaseModel):
    confirmed: bool = False
    purpose: Literal["rich_layout_recognition", "text_recognition"] = "rich_layout_recognition"


def _service(request: Request) -> KBService:
    return KBService(get_request_workspace(request))


def _runtime_for(workspace: str):
    if workspace == get_workspace():
        return get_runtime_context()
    return get_library_runtime_context(workspace)


def _preferred_provider(requested: str | None, task: str | None = None) -> tuple[str | None, str | None]:
    """返回 (provider_name, model)。preference 存 `provider::model`（P5G.4）。"""
    from web.backend.deps import parse_provider_ref

    if requested:
        return parse_provider_ref(requested)
    config = get_config()
    preferences = get_preferences(config)
    if task:
        selected = preferences.get("ai", {}).get("task_providers", {}).get(task, "default")
        if selected and selected != "default":
            return parse_provider_ref(selected)
    return parse_provider_ref(preferences.get("ai", {}).get("default_provider"))


def _configure_wiki_provider(provider):
    if provider is not None:
        if hasattr(provider, "timeout"):
            provider.timeout = 120
        if hasattr(provider, "max_retries"):
            provider.max_retries = 2
    return provider


def _public_sync(result: dict) -> dict:
    public = {
        key: value for key, value in result.items()
        if key not in {"rag_index_path", "graph_store_path"}
    }
    public["errors"] = [
        {
            "source": item.get("source", ""),
            "error": "This file could not be indexed.",
        }
        for item in public.get("errors", [])
    ]
    return public


@router.get("/status")
def status(request: Request) -> dict:
    result = _service(request).status()
    if not result.get("ok"):
        raise APIError(404, "knowledge_base_not_found", result["error"])
    return result


@router.post("/sync")
def sync(body: KBSyncRequest, request: Request) -> dict:
    result = unwrap_service_result(_service(request).sync(
        vault_path=body.vault_path,
        course_dir=body.course_dir,
        mode=body.mode,
        config=get_config(),
    ))
    return _public_sync(result)


@router.post("/import")
async def import_files(
    request: Request,
    files: list[UploadFile] = File(...),
    duplicate_strategy: str = Form("keep_existing"),
) -> dict:
    payload = []
    for upload in files:
        content = await upload.read(_MAX_UPLOAD_BYTES + 1)
        if len(content) > _MAX_UPLOAD_BYTES:
            raise APIError(
                413,
                "file_too_large",
                f"File exceeds 25 MB limit: {upload.filename or '(unnamed)'}",
            )
        payload.append((upload.filename or "", content))
    # Parsing/extraction is CPU- and disk-bound; running it inline here would
    # freeze the event loop for every concurrent request.
    service_result = await run_in_threadpool(
        lambda: _service(request).import_files(
            payload,
            config=get_config(),
            duplicate_strategy=duplicate_strategy,
        )
    )
    result = unwrap_service_result(service_result)
    # 全库增量同步单列一个字段：它可以比这批大（资料库里别的文件也变了），
    # 但**不能**拿来当本次上传的计数（审查 F09）。
    result["library_sync"] = _public_sync(result["library_sync"])
    return result


async def _read_import_uploads(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    """E8 的共用上传读取（与旧 /import 同一套 25MB 限制）。"""
    payload: list[tuple[str, bytes]] = []
    for upload in files:
        content = await upload.read(_MAX_UPLOAD_BYTES + 1)
        if len(content) > _MAX_UPLOAD_BYTES:
            raise APIError(
                413,
                "file_too_large",
                f"File exceeds 25 MB limit: {upload.filename or '(unnamed)'}",
            )
        payload.append((upload.filename or "", content))
    return payload


@router.post("/imports", status_code=202)
async def start_import(
    request: Request,
    files: list[UploadFile] = File(...),
    duplicate_strategy: str = Form("keep_existing"),
) -> dict:
    """开始一次导入，立刻返回 import_id（E8：进度与取消都靠它寻址）。

    取消是**协作式**的：它在文件边界生效，已经收下的文件保持收下
    （docs/CANCELLATION_DESIGN.md：Python 杀不了线程，我们不假装能）。
    """
    payload = await _read_import_uploads(files)
    if not payload:
        raise APIError(400, "no_files", "没有收到文件。")
    # 请求上下文不能在后台线程里再用，服务对象在这里先取好。
    service = _service(request)
    config = get_config()
    run = _import_registry.start(len(payload))

    def work() -> None:
        try:
            result = service.import_files(
                payload,
                config=config,
                duplicate_strategy=duplicate_strategy,
                cancel_token=run.token,
                progress=lambda event: _import_registry.record_progress(run.import_id, event),
            )
        except Exception as exc:  # 后台线程的异常必须落进 run 状态，不能静默消失
            _import_registry.finish(run.import_id, error=str(exc))
            return
        _import_registry.finish(run.import_id, result=result)

    threading.Thread(target=work, name=f"import-{run.import_id}", daemon=True).start()
    return {"ok": True, "import_id": run.import_id}


@router.get("/imports/{import_id}")
def import_status(import_id: str) -> dict:
    run = _import_registry.get(import_id)
    if run is None:
        raise APIError(404, "import_not_found", "这次导入已经不存在了。")
    snapshot = run.snapshot()
    if snapshot.get("result") is not None:
        snapshot["result"] = {
            **snapshot["result"],
            "library_sync": _public_sync(snapshot["result"].get("library_sync") or {}),
        }
    return snapshot


@router.post("/imports/{import_id}/cancel")
def cancel_import(import_id: str) -> dict:
    if not _import_registry.cancel(import_id):
        raise APIError(404, "import_not_found", "这次导入已经不存在了。")
    return {"ok": True, "import_id": import_id, "cancelled": True}


@router.get("/tree")
def knowledge_tree(request: Request) -> dict:
    """只读文件夹树（E17 ②）：真实文件夹 + 资料徽章 + 已忽略计数。"""
    return unwrap_service_result(_service(request).tree())


@router.get("/documents")
def documents(request: Request, course: str | None = None, collection: str = "all") -> dict:
    return unwrap_service_result(_service(request).list_documents(
        course=course,
        collection=collection,
    ))


@router.get("/wiki/maintenance")
def wiki_maintenance_status(request: Request) -> dict:
    return unwrap_service_result(_service(request).wiki_health())


@router.get("/wiki/coverage")
def wiki_document_coverage(request: Request) -> dict:
    return unwrap_service_result(_service(request).wiki_coverage())


@router.post("/wiki/maintenance")
def maintain_wiki(body: WikiMaintenanceRequest, request: Request) -> dict:
    return unwrap_service_result(_service(request).maintain_wiki(body.action))


@router.post("/wiki/repair-plans")
def create_wiki_repair_plan(request: Request) -> dict:
    return unwrap_service_result(_service(request).maintain_wiki("plan"))


@router.get("/wiki/repair-plans/{plan_id}")
def get_wiki_repair_plan(plan_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).get_wiki_repair_plan(plan_id),
        status_code=404,
        code="wiki_repair_plan_not_found",
    )


@router.post("/wiki/repair-plans/{plan_id}/draft-ai")
def draft_wiki_repair_plan(plan_id: str, body: WikiRepairDraftRequest, request: Request) -> dict:
    workspace = get_request_workspace(request)
    try:
        provider = _configure_wiki_provider(_runtime_for(workspace).create_provider(*_preferred_provider(body.provider)))
    except ValueError as exc:
        raise APIError(409, "provider_unavailable", str(exc)) from exc
    return unwrap_service_result(
        _service(request).draft_wiki_repair_plan(plan_id, provider),
        status_code=409,
        code="wiki_repair_draft_failed",
    )


@router.post("/wiki/repair-plans/{plan_id}/apply")
def apply_wiki_repair_plan(plan_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).apply_wiki_repair_plan(plan_id, config=get_config()),
        status_code=409,
        code="wiki_repair_plan_not_applicable",
    )


@router.post("/wiki/pages")
def create_wiki_page(body: WikiPageCreateRequest, request: Request) -> dict:
    return unwrap_service_result(_service(request).create_wiki_page(
        title=body.title, body=body.body, tags=body.tags, related=body.related, config=get_config(),
    ), status_code=409, code="wiki_page_create_failed")


@router.get("/wiki/pages/{document_id}")
def get_wiki_page(document_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).get_wiki_page(document_id), status_code=404, code="wiki_page_not_found",
    )


@router.patch("/wiki/pages/{document_id}")
def update_wiki_page(document_id: str, body: WikiPageUpdateRequest, request: Request) -> dict:
    result = _service(request).update_wiki_page(
        document_id,
        expected_revision=body.expected_revision,
        title=body.title,
        body=body.body,
        tags=body.tags,
        related=body.related,
        config=get_config(),
    )
    return unwrap_service_result(result, status_code=409, code="wiki_page_revision_conflict")


@router.post("/wiki/pages/{document_id}/archive")
def archive_wiki_page(document_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).archive_wiki_page(document_id, config=get_config()),
        status_code=409,
        code="wiki_page_archive_failed",
    )


@router.post("/wiki/pages/{document_id}/restore")
def restore_wiki_page(document_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).restore_wiki_page(document_id, config=get_config()),
        status_code=409,
        code="wiki_page_restore_failed",
    )


@router.post("/wiki/maintenance/semantic")
def semantic_wiki_review(body: WikiSemanticReviewRequest, request: Request) -> dict:
    workspace = get_request_workspace(request)
    try:
        provider = _runtime_for(workspace).create_provider(*_preferred_provider(body.provider))
    except ValueError as exc:
        raise APIError(409, "provider_unavailable", str(exc)) from exc
    return unwrap_service_result(
        _service(request).review_wiki_semantics(provider),
        code="wiki_semantic_review_failed",
    )


@router.post("/wiki/plans")
def create_wiki_plan(body: WikiPlanRequest, request: Request) -> dict:
    workspace = get_request_workspace(request)
    try:
        provider = _runtime_for(workspace).create_provider(*_preferred_provider(body.provider))
    except ValueError as exc:
        raise APIError(409, "provider_unavailable", str(exc)) from exc
    return unwrap_service_result(
        _service(request).create_wiki_plan(
            provider,
            document_ids=body.document_ids,
            wiki_document_ids=body.wiki_document_ids,
            course=body.course,
            action=body.action,
            instruction=body.instruction,
        ),
        code="wiki_plan_failed",
    )


@router.post("/wiki/migrations/preview")
def preview_wiki_migration(request: Request) -> dict:
    return unwrap_service_result(
        _service(request).create_wiki_migration_plan(),
        code="wiki_migration_preview_failed",
    )


@router.get("/wiki/plans/{plan_id}")
def wiki_plan(plan_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).get_wiki_plan(plan_id),
        status_code=404,
        code="wiki_plan_not_found",
    )


@router.post("/wiki/plans/{plan_id}/apply")
def apply_wiki_plan(plan_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).apply_wiki_plan(plan_id, config=get_config()),
        status_code=409,
        code="wiki_plan_not_applicable",
    )


@router.post("/wiki/plans/{plan_id}/recover")
def recover_wiki_plan(plan_id: str, body: WikiPlanRecoveryRequest, request: Request) -> dict:
    workspace = get_request_workspace(request)
    provider = None
    if body.strategy == "regenerate":
        try:
            provider = _runtime_for(workspace).create_provider(*_preferred_provider(body.provider))
        except ValueError as exc:
            raise APIError(409, "provider_unavailable", str(exc)) from exc
    return unwrap_service_result(
        _service(request).recover_wiki_plan(
            plan_id,
            body.strategy,
            llm_provider=provider,
            config=get_config(),
        ),
        status_code=409,
        code="wiki_plan_recovery_failed",
    )


@router.post("/wiki/runs")
def create_wiki_run(body: WikiRunRequest, request: Request) -> dict:
    workspace = get_request_workspace(request)
    provider = None
    discovery_provider = None
    try:
        if body.generation_mode != "catalog":
            provider = _configure_wiki_provider(_runtime_for(workspace).create_provider(*_preferred_provider(body.provider, "wiki_drafting")))
            discovery_provider = _configure_wiki_provider(_runtime_for(workspace).create_provider(*_preferred_provider(body.provider, "wiki_discovery")))
    except ValueError as exc:
        raise APIError(409, "provider_unavailable", str(exc)) from exc
    return unwrap_service_result(
        _service(request).start_wiki_run(
            provider,
            action=body.action,
            scope_mode=body.scope_mode,
            document_ids=body.document_ids,
            course=body.course,
            topic=body.topic,
            instruction=body.instruction,
            config=get_config(),
            generation_mode=body.generation_mode,
            budget=body.budget,
            force_regenerate=body.force_regenerate,
            discovery_provider=discovery_provider,
        ),
        status_code=409,
        code="wiki_run_failed",
    )


@router.post("/wiki/runs/estimate")
def estimate_wiki_run(body: WikiRunRequest, request: Request) -> dict:
    config = get_config()
    provider_name, _provider_model = _preferred_provider(body.provider, "wiki_drafting") or (None, None)
    provider_name = provider_name or ""
    provider_config = (config.get("llm", {}).get("providers") or {}).get(provider_name, {})
    return unwrap_service_result(_service(request).estimate_wiki_run(
        scope_mode=body.scope_mode,
        document_ids=body.document_ids,
        course=body.course,
        topic=body.topic,
        instruction=body.instruction,
        generation_mode=body.generation_mode,
        provider_name=provider_name,
        model=str(provider_config.get("model") or ""),
        config=config,
    ), status_code=409, code="wiki_run_estimate_failed")


@router.get("/wiki/runs/{run_id}")
def get_wiki_run(run_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).get_wiki_run(run_id),
        status_code=404,
        code="wiki_run_not_found",
    )


@router.post("/wiki/runs/{run_id}/resume")
def resume_wiki_run(run_id: str, body: WikiRunResumeRequest, request: Request) -> dict:
    workspace = get_request_workspace(request)
    try:
        provider = _configure_wiki_provider(_runtime_for(workspace).create_provider(*_preferred_provider(body.provider, "wiki_drafting")))
        discovery_provider = _configure_wiki_provider(_runtime_for(workspace).create_provider(*_preferred_provider(body.provider, "wiki_discovery")))
    except ValueError as exc:
        raise APIError(409, "provider_unavailable", str(exc)) from exc
    return unwrap_service_result(
        _service(request).resume_wiki_run(run_id, provider, body.additional_budget, discovery_provider),
        status_code=409,
        code="wiki_run_resume_failed",
    )


@router.post("/wiki/runs/{run_id}/cancel")
def cancel_wiki_run(run_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).cancel_wiki_run(run_id), status_code=409, code="wiki_run_not_cancellable",
    )


@router.get("/wiki/runs/{run_id}/usage")
def wiki_run_usage(run_id: str, request: Request) -> dict:
    return unwrap_service_result(_service(request).wiki_run_usage(run_id))


@router.post("/wiki/checkpoints/{checkpoint_id}/restore")
def restore_wiki_checkpoint(checkpoint_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).undo_wiki_checkpoint(checkpoint_id, config=get_config()),
        status_code=409,
        code="wiki_checkpoint_not_restorable",
    )


@router.get("/wiki/tasks")
def wiki_tasks(request: Request) -> dict:
    return unwrap_service_result(_service(request).wiki_tasks())


@router.post("/wiki/tasks/{task_id}/cancel")
def cancel_wiki_task(task_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).cancel_wiki_task(task_id),
        status_code=409,
        code="wiki_task_not_cancellable",
    )


@router.post("/wiki/tasks/{task_id}/retry")
def retry_wiki_task(task_id: str, body: WikiTaskRetryRequest, request: Request) -> dict:
    workspace = get_request_workspace(request)
    service = _service(request)
    task = next((item for item in service.wiki_tasks().get("tasks", []) if item.get("task_id") == task_id), None)
    provider = None
    if task and task.get("operation") in {"plan", "orchestrate"}:
        try:
            provider = _runtime_for(workspace).create_provider(*_preferred_provider(body.provider))
        except ValueError as exc:
            raise APIError(409, "provider_unavailable", str(exc)) from exc
    return unwrap_service_result(
        service.retry_wiki_task(task_id, provider, config=get_config()),
        status_code=409,
        code="wiki_task_not_retryable",
    )


@router.get("/documents/{document_id}")
def document_detail(document_id: str, request: Request) -> dict:
    result = _service(request).get_document(document_id)
    if not result.get("ok"):
        raise APIError(404, "document_not_found", result["error"])
    return result


@router.get("/ocr/status")
def ocr_status(request: Request) -> dict:
    return unwrap_service_result(_service(request).ocr_status(get_config()))


@router.get("/documents/{document_id}/extraction")
def document_extraction(document_id: str, request: Request) -> dict:
    result = _service(request).get_document_extraction(document_id)
    if not result.get("ok"):
        raise APIError(404, "document_not_found", result["error"])
    return result


@router.post("/documents/{document_id}/ocr")
async def document_ocr(
    document_id: str,
    body: DocumentOcrRequest,
    request: Request,
) -> dict:
    result = await run_in_threadpool(
        _service(request).run_document_ocr,
        document_id,
        confirmed=body.confirmed,
        purpose=body.purpose,
        config=get_config(),
    )
    return unwrap_service_result(result)


@router.get("/documents/{document_id}/impact")
def document_impact(document_id: str, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).document_impact(document_id),
        status_code=404,
        code="document_not_found",
    )


class OrganizeProposalRequest(BaseModel):
    use_model: bool = False
    provider: str | None = None


@router.post("/organize/apply")
def apply_organization(body: dict, request: Request) -> dict:
    """执行整理建议：把散落资料收进文件夹（身份保留），返回可撤销清单（E17 ⑤）。"""
    return unwrap_service_result(
        _service(request).apply_organization(
            [str(item) for item in (body.get("items") or [])],
            str(body.get("target_folder") or ""),
            config=get_config(),
        ),
        code="organization_failed",
    )


@router.post("/organize/undo")
def undo_organization(body: dict | None = None, request: Request = None) -> dict:
    """一键撤销上一步整理（E17 ⑤）。

    不传 `moves` 时撤销的是**服务端台账里的最后一步** —— 界面刷新或应用重启后
    仍然撤销得回来。
    """
    payload = body or {}
    moves = payload.get("moves") or []
    return unwrap_service_result(
        _service(request).undo_organization(
            [item for item in moves if isinstance(item, dict)],
            batch_id=str(payload.get("batch_id") or ""),
            config=get_config(),
        ),
        code="organization_undo_failed",
    )


@router.get("/organize/state")
def organization_state(request: Request) -> dict:
    """还有没有一步可以撤销（E17 ⑤）：界面刷新后据此决定是否显示「撤销」。"""
    return unwrap_service_result(_service(request).organization_state())


@router.get("/organize/proposals")
def organization_proposals(request: Request) -> dict:
    """整理建议（E17 ⑤ 前半）：给出可复核的建议，**一份文件都不动**。"""
    return unwrap_service_result(_service(request).propose_organization())


@router.post("/organize/proposals")
def organization_proposals_with_model(body: OrganizeProposalRequest, request: Request) -> dict:
    """让模型提出归类（E17 ⑤）：仍然**一份文件都不动**，且只提议。

    模型拿不到任何写权限：文件清单由服务端给，服务端也只接受真实存在的文件与
    合法的目标文件夹；模型不可用时如实降级回规则建议（`source` / `degraded`
    会说明这次到底是谁提的）。
    """
    service = _service(request)
    if not body.use_model:
        return unwrap_service_result(service.propose_organization())
    workspace = get_request_workspace(request)
    try:
        provider = _runtime_for(workspace).create_provider(*_preferred_provider(body.provider))
    except ValueError as exc:
        raise APIError(409, "provider_unavailable", str(exc)) from exc
    return unwrap_service_result(service.propose_organization(llm_provider=provider))


@router.post("/folders")
def create_folder(body: dict, request: Request) -> dict:
    """新建文件夹（E17 ③）。"""
    return unwrap_service_result(_service(request).create_folder(str(body.get("path") or "")))


@router.post("/folders/delete")
def delete_folder(body: dict, request: Request) -> dict:
    """删文件夹=只删容器：资料移回库根，一份都不删（E17 ③）。"""
    result = unwrap_service_result(
        _service(request).delete_folder(
            str(body.get("path") or ""), mode=str(body.get("mode") or "ungroup"), config=get_config(),
        ),
        code="folder_not_deletable",
    )
    result["sync"] = _public_sync(result["sync"])
    return result


@router.post("/documents/{document_id}/move")
def move_document(document_id: str, body: dict, request: Request) -> dict:
    """重命名/移动资料：身份保留、引用与证据跟着迁移（E17 ③）。"""
    result = unwrap_service_result(
        _service(request).move_document(document_id, str(body.get("path") or ""), config=get_config()),
        code="document_not_movable",
    )
    result["sync"] = _public_sync(result["sync"])
    return result


@router.post("/documents/{document_id}/anchors")
def create_document_anchor(document_id: str, body: dict, request: Request) -> dict:
    """W1 E7：chunk 级划线锚点（四元组 + 引文）。"""
    from service.anchor_service import AnchorService

    result = AnchorService(get_request_workspace(request)).create(
        document_id=document_id,
        chunk_id=str(body.get("chunk_id") or ""),
        quote=str(body.get("quote") or ""),
        char_start=body.get("char_start"),
        char_end=body.get("char_end"),
        note=str(body.get("note") or ""),
    )
    return unwrap_service_result(result, code="anchor_create_failed")


@router.get("/documents/{document_id}/anchors")
def list_document_anchors(document_id: str, request: Request) -> dict:
    """列出该资料的划线，并**逐条报告还能不能指到**（exact / relocated / stale）。"""
    from service.anchor_service import AnchorService

    return AnchorService(get_request_workspace(request)).list_for_document(document_id)


@router.delete("/anchors/{anchor_id}")
def delete_document_anchor(anchor_id: str, request: Request) -> dict:
    from service.anchor_service import AnchorService

    return unwrap_service_result(
        AnchorService(get_request_workspace(request)).delete(anchor_id),
        code="anchor_not_found",
    )


@router.get("/archive")
def list_archive(request: Request) -> dict:
    """已归档的资料（E17 ③）：归档只是移走，永远可以恢复。"""
    return unwrap_service_result(_service(request).list_archive())


@router.post("/archive/{entry_id}/restore")
def restore_archive(entry_id: str, request: Request) -> dict:
    result = unwrap_service_result(
        _service(request).restore_archived(entry_id, config=get_config()),
        code="archive_restore_failed",
    )
    result["sync"] = _public_sync(result["sync"])
    return result


@router.delete("/documents/{document_id}")
def delete_document(document_id: str, request: Request) -> dict:
    result = unwrap_service_result(
        _service(request).delete_document(document_id, config=get_config()),
        code="document_not_deletable",
    )
    result["sync"] = _public_sync(result["sync"])
    return result


class DocumentEditRequest(BaseModel):
    content: str
    expected_hash: str | None = None
    conflict_action: Literal["overwrite", "abandon", "save_as_new"] = "overwrite"


@router.get("/documents/{document_id}/content")
def document_content(document_id: str, request: Request) -> dict:
    return unwrap_service_result(
        DocumentEditService(get_request_workspace(request)).read(document_id),
        status_code=404,
        code="document_not_found",
    )


@router.get("/documents/{document_id}/asset")
def document_asset(document_id: str, path: str, request: Request) -> FileResponse:
    """Serve an image next to a document, so rendered markdown keeps its images.

    Same containment rule as the original file itself: markdown is not a trusted
    path source, and only files inside the workspace are ever returned.
    """
    result = unwrap_service_result(
        DocumentEditService(get_request_workspace(request)).raw_asset(document_id, path),
        status_code=404,
        code="asset_not_found",
    )
    return FileResponse(
        result["path"],
        media_type=result["media_type"],
        filename=result["filename"],
        content_disposition_type="inline",
    )


@router.get("/documents/{document_id}/raw")
def document_raw(document_id: str, request: Request) -> FileResponse:
    """Serve the original file, read-only (原文查看).

    Parsing flattens tables and drops images, so the reader has to be able to
    look at the file itself - the same thing Obsidian shows. Inline disposition
    is what lets the browser's own PDF viewer take over instead of downloading.
    """
    result = unwrap_service_result(
        DocumentEditService(get_request_workspace(request)).raw_file(document_id),
        status_code=404,
        code="document_not_found",
    )
    return FileResponse(
        result["path"],
        media_type=result["media_type"],
        filename=result["filename"],
        content_disposition_type="inline",
    )


@router.put("/documents/{document_id}/content")
def edit_document(document_id: str, body: DocumentEditRequest, request: Request) -> dict:
    result = unwrap_service_result(
        DocumentEditService(get_request_workspace(request)).edit(
            document_id,
            body.content,
            expected_hash=body.expected_hash,
            conflict_action=body.conflict_action,
            config=get_config(),
        ),
        code="document_edit_failed",
    )
    if "sync" in result:
        result["sync"] = _public_sync(result["sync"])
    return result


@router.get("/documents/{document_id}/versions")
def document_versions(document_id: str, request: Request) -> dict:
    return unwrap_service_result(
        DocumentEditService(get_request_workspace(request)).list_versions(document_id),
        status_code=404,
        code="document_not_found",
    )


@router.post("/documents/{document_id}/versions/{version_id}/rollback")
def rollback_document(document_id: str, version_id: str, request: Request) -> dict:
    result = unwrap_service_result(
        DocumentEditService(get_request_workspace(request)).rollback(
            document_id, version_id, config=get_config()
        ),
        code="document_rollback_failed",
    )
    if "sync" in result:
        result["sync"] = _public_sync(result["sync"])
    return result


class DocumentProposalRequest(BaseModel):
    instruction: str
    provider: str | None = None


class NewDocumentProposalRequest(BaseModel):
    title: str
    content: str
    reason: str = ""


@router.post("/documents/{document_id}/proposals")
def create_document_proposal(document_id: str, body: DocumentProposalRequest, request: Request) -> dict:
    workspace = get_request_workspace(request)
    try:
        provider = _runtime_for(workspace).create_provider(*_preferred_provider(body.provider))
    except ValueError as exc:
        raise APIError(409, "provider_unavailable", str(exc)) from exc
    return unwrap_service_result(
        DocumentProposalService(workspace).create_proposal(document_id, body.instruction, provider),
        code="proposal_failed",
    )


@router.post("/proposals")
def create_new_document_proposal(body: NewDocumentProposalRequest, request: Request) -> dict:
    return unwrap_service_result(
        DocumentProposalService(get_request_workspace(request)).create_new_document_proposal(
            body.title, body.content, body.reason
        ),
        code="proposal_failed",
    )


@router.get("/proposals/{proposal_id}")
def get_document_proposal(proposal_id: str, request: Request) -> dict:
    return unwrap_service_result(
        DocumentProposalService(get_request_workspace(request)).get_proposal(proposal_id),
        status_code=404,
        code="proposal_not_found",
    )


@router.post("/proposals/{proposal_id}/apply")
def apply_document_proposal(proposal_id: str, request: Request) -> dict:
    return unwrap_service_result(
        DocumentProposalService(get_request_workspace(request)).apply_proposal(proposal_id, config=get_config()),
        code="proposal_apply_failed",
    )


@router.post("/proposals/{proposal_id}/undo")
def undo_document_proposal(proposal_id: str, request: Request) -> dict:
    return unwrap_service_result(
        DocumentProposalService(get_request_workspace(request)).undo_proposal(proposal_id, config=get_config()),
        code="proposal_undo_failed",
    )


class ConceptUpdateRequest(BaseModel):
    name: str | None = None
    definition: str | None = None
    aliases: list[str] | None = None
    note: str | None = None


class RelationshipCreateRequest(BaseModel):
    from_id: str
    to_id: str
    rel_type: str
    note: str = ""


@router.patch("/concepts/{concept_id}")
def update_concept(concept_id: str, body: ConceptUpdateRequest, request: Request) -> dict:
    if all(value is None for value in (body.name, body.definition, body.aliases, body.note)):
        raise APIError(400, "invalid_request", "At least one field is required.")
    return unwrap_service_result(
        ConceptService(get_request_workspace(request)).update_concept(
            concept_id,
            name=body.name,
            definition=body.definition,
            aliases=body.aliases,
            note=body.note,
        ),
        code="concept_update_failed",
    )


@router.post("/relationships")
def create_relationship(body: RelationshipCreateRequest, request: Request) -> dict:
    return unwrap_service_result(
        ConceptService(get_request_workspace(request)).create_relationship(
            from_id=body.from_id,
            to_id=body.to_id,
            rel_type=body.rel_type,
            note=body.note,
        ),
        code="relationship_create_failed",
    )


@router.delete("/relationships/{rel_id}")
def delete_relationship(rel_id: str, request: Request) -> dict:
    return unwrap_service_result(
        ConceptService(get_request_workspace(request)).delete_relationship(rel_id),
        code="relationship_delete_failed",
    )


@router.post("/search")
def search(body: KBSearchRequest, request: Request) -> dict:
    return unwrap_service_result(_service(request).search(
        query=body.query,
        course=body.course,
        top_k=body.top_k,
        mode=body.mode,
        config=get_config(),
    ))
