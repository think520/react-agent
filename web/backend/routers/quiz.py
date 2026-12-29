"""Practice session endpoints."""

from __future__ import annotations

import json
import queue
import threading

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from service.quiz_service import QuizService
from web.backend.deps import get_preferences, get_config, get_request_workspace, parse_provider_ref
from web.backend.errors import APIError, unwrap_service_result

router = APIRouter()


class GenerateQuestionsRequest(BaseModel):
    query: str = Field(..., min_length=1)
    course: str | None = None
    count: int = Field(default=5, ge=1, le=15)
    document_ids: list[str] = Field(default_factory=list, max_length=50)
    web_research_id: str | None = Field(default=None, max_length=64)
    web_confirmed: bool = False
    # S6 / D9: "search" extracts the questions a page already contains instead of
    # authoring new ones.
    mode: str = Field(default="generate", pattern="^(generate|search)$")


class StartQuizRequest(BaseModel):
    count: int = Field(default=5, ge=1, le=15)
    course: str | None = None
    question_type: str | None = None
    question_ids: list[int] = Field(default_factory=list, max_length=15)
    origin: str = Field(default="practice", pattern="^(practice|review|chat)$")
    personalization: list[dict] = Field(default_factory=list, max_length=8)


class SubmitAnswerRequest(BaseModel):
    practice_session_id: int
    question_id: int
    answer: str = Field(..., min_length=1)


class WrongAnswerVariantRequest(BaseModel):
    attempt_id: int = Field(..., ge=1)


class QuestionPipelineRequest(BaseModel):
    """W1 E5：三阶段逐题生成。"""

    topic: str = Field(..., min_length=1, max_length=500)
    count: int = Field(default=5, ge=1, le=15)
    document_ids: list[str] = Field(default_factory=list, max_length=50)
    # W1 E5：课程范围（可选）。练习页目前只发 document_ids，API 调用方可以用它限定课程。
    course: str | None = Field(default=None, max_length=200)


@router.post("/pipeline/stream")
def stream_question_pipeline(body: QuestionPipelineRequest, request: Request) -> StreamingResponse:
    """逐题生成并**边出边发**：每题就绪即一个 SSE 帧（"每题就绪即渲染"的传输层）。

    管线在工作线程里跑（它要调模型），事件经队列回到这个生成器。客户端断开时
    取消令牌置位 —— 已经落库的题保留（取消不删东西）。
    """
    from core.cancellation import CancelToken
    from quiz.pipeline import run_question_pipeline

    workspace = get_request_workspace(request)
    config = get_config()
    preferences = get_preferences(config)
    pref_provider, pref_model = parse_provider_ref(
        (preferences.get("ai") or {}).get("default_provider")
    )
    personalization = ""
    if bool((preferences.get("memory") or {}).get("enabled", True)):
        try:
            from service.memory_service import MemoryService

            personalization = str(
                MemoryService(workspace).personalization_context(body.topic).get("content") or ""
            )
        except Exception:
            personalization = ""
    token = CancelToken()
    events: queue.Queue = queue.Queue()
    done = threading.Event()

    def worker() -> None:
        try:
            result = run_question_pipeline(
                workspace=workspace,
                topic=body.topic,
                count=body.count,
                config=config,
                provider_name=pref_provider,
                model=pref_model,
                document_ids=body.document_ids or None,
                course=body.course,
                personalization=personalization,
                on_event=events.put,
                cancel_token=token,
            )
            events.put({"event": "pipeline_result", **result})
        except Exception as exc:  # pragma: no cover - 兜底，具体异常依生成实现而定
            events.put({"event": "pipeline_failed", "code": "internal_error", "error": str(exc)})
        finally:
            done.set()
            events.put(None)

    threading.Thread(target=worker, name="question-pipeline", daemon=True).start()

    def frames():
        try:
            while True:
                try:
                    event = events.get(timeout=1.0)
                except queue.Empty:
                    if done.is_set():
                        break
                    yield ": keepalive\n\n"
                    continue
                if event is None:
                    break
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        finally:
            # 客户端断开（或正常结束）都置位：线程自己会在下一题边界停下。
            token.cancel()

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _service(request: Request) -> QuizService:
    return QuizService(get_request_workspace(request), config=get_config())


@router.post("/questions")
def generate_questions(body: GenerateQuestionsRequest, request: Request) -> dict:
    config = get_config()
    preferences = get_preferences(config)
    search = preferences.get("search") or {}
    return unwrap_service_result(_service(request).generate_questions(
        query=body.query,
        course=body.course,
        count=body.count,
        document_ids=body.document_ids,
        web_research_id=body.web_research_id,
        web_confirmed=body.web_confirmed,
        search_permission=search.get("permission", "ask"),
        search_provider=search.get("provider", "auto"),
        jina_fallback=bool(search.get("jina_fallback", True)),
        memory_enabled=bool(preferences.get("memory", {}).get("enabled", True)),
        mode=body.mode,
    ))


@router.post("/sessions")
def start_quiz(body: StartQuizRequest, request: Request) -> dict:
    return _start_practice_payload(unwrap_service_result(_service(request).start_quiz(
        count=body.count,
        course=body.course,
        question_type=body.question_type,
        question_ids=body.question_ids,
        origin=body.origin,
        personalization=body.personalization,
    )))


class BankBookmarkRequest(BaseModel):
    question_id: int = Field(..., ge=1)
    bookmarked: bool = True


class BankPracticeRequest(BaseModel):
    question_ids: list[int] = Field(default_factory=list, max_length=15)
    set_id: int | None = Field(default=None, ge=1)
    state: str = Field(
        default="all",
        pattern="^(all|unanswered|correct|partial|incorrect|bookmarked)$",
    )
    question_type: str | None = Field(
        default=None, pattern="^(single_choice|true_false|short_answer)$"
    )
    difficulty: str | None = Field(default=None, pattern="^(easy|medium|hard)$")
    source: str | None = Field(default=None, max_length=512)
    course: str | None = None
    concept: str | None = None
    query: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=5, ge=1, le=15)


def _start_practice_payload(result: dict) -> dict:
    return {
        "practice_session_id": result["session_id"],
        "question_ids": result["question_ids"],
        "questions": result["questions"],
    }


@router.get("/bank")
def bank(
    request: Request,
    # Validated, not silently normalised: a typo must not quietly return a
    # different result set than the one that was asked for.
    state: str = Query(
        default="all",
        pattern="^(all|unanswered|correct|partial|incorrect|bookmarked)$",
    ),
    # 「问 AI」hands a question id to the chat; the agent reads it back through the
    # bank so an unanswered question still cannot leak its answer.
    question_id: int | None = Query(default=None, ge=1),
    # Viewing one named set is just another bank filter, so the list, the state
    # tabs and the bulk practice all keep working inside it.
    set_id: int | None = Query(default=None, ge=1),
    qtype: str | None = Query(default=None, pattern="^(single_choice|true_false|short_answer)$"),
    difficulty: str | None = Query(default=None, pattern="^(easy|medium|hard)$"),
    source: str | None = Query(default=None, max_length=512),
    course: str | None = None,
    concept: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = 50,
    offset: int = 0,
) -> dict:
    return unwrap_service_result(_service(request).get_bank(
        state=state,
        question_id=question_id,
        set_id=set_id,
        qtype=qtype,
        difficulty=difficulty,
        source=source,
        course=course,
        concept=concept,
        query=q,
        limit=limit,
        offset=offset,
    ))


@router.post("/bank/bookmark")
def bank_bookmark(body: BankBookmarkRequest, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).bookmark_question(body.question_id, body.bookmarked)
    )


@router.post("/bank/practice")
def bank_practice(body: BankPracticeRequest, request: Request) -> dict:
    return _start_practice_payload(unwrap_service_result(
        _service(request).start_bank_practice(
            body.question_ids,
            state=body.state,
            set_id=body.set_id,
            qtype=body.question_type,
            difficulty=body.difficulty,
            source=body.source,
            course=body.course,
            concept=body.concept,
            query=body.query,
            limit=body.limit,
        )
    ))


@router.delete("/bank/{question_id}")
def delete_bank_question(question_id: int, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).delete_question(question_id),
        status_code=404,
        code="question_not_found",
    )


class QuestionSetCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    question_ids: list[int] = Field(default_factory=list, max_length=200)
    state: str = Field(
        default="all",
        pattern="^(all|unanswered|correct|partial|incorrect|bookmarked)$",
    )
    question_type: str | None = Field(
        default=None, pattern="^(single_choice|true_false|short_answer)$"
    )
    difficulty: str | None = Field(default=None, pattern="^(easy|medium|hard)$")
    source: str | None = Field(default=None, max_length=512)
    concept: str | None = None
    query: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=200, ge=1, le=200)


class QuestionSetRenameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


class QuestionSetItemRequest(BaseModel):
    question_id: int = Field(..., ge=1)


@router.get("/sets")
def list_question_sets(request: Request) -> dict:
    return unwrap_service_result(_service(request).list_question_sets())


@router.post("/sets")
def create_question_set(body: QuestionSetCreateRequest, request: Request) -> dict:
    return unwrap_service_result(_service(request).create_question_set(
        body.name,
        body.question_ids,
        state=body.state,
        concept=body.concept,
        qtype=body.question_type,
        difficulty=body.difficulty,
        source=body.source,
        query=body.query,
        limit=body.limit,
    ))


@router.get("/sets/{set_id}")
def get_question_set(set_id: int, request: Request) -> dict:
    return unwrap_service_result(_service(request).get_question_set(set_id))


@router.patch("/sets/{set_id}")
def rename_question_set(set_id: int, body: QuestionSetRenameRequest, request: Request) -> dict:
    return unwrap_service_result(_service(request).rename_question_set(set_id, body.name))


@router.delete("/sets/{set_id}")
def delete_question_set(set_id: int, request: Request) -> dict:
    return unwrap_service_result(_service(request).delete_question_set(set_id))


@router.post("/sets/{set_id}/items")
def add_set_item(set_id: int, body: QuestionSetItemRequest, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).add_question_to_set(set_id, body.question_id)
    )


@router.delete("/sets/{set_id}/items/{question_id}")
def remove_set_item(set_id: int, question_id: int, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).remove_question_from_set(set_id, question_id)
    )


@router.post("/sets/{set_id}/practice")
def practice_question_set(set_id: int, request: Request, limit: int = 15) -> dict:
    return _start_practice_payload(unwrap_service_result(
        _service(request).start_set_practice(set_id, limit=limit)
    ))


class RestoreBankRequest(BaseModel):
    backup: dict


def _export_filters(
    state: str,
    set_id: int | None,
    concept: str | None,
    question_type: str | None,
    difficulty: str | None,
    source: str | None,
    q: str | None,
) -> dict:
    return {
        "state": state,
        "set_id": set_id,
        "concept": concept,
        "qtype": question_type,
        "difficulty": difficulty,
        "source": source,
        "query": q,
    }


@router.get("/export/markdown")
def export_bank_markdown(
    request: Request,
    state: str = Query(
        default="all",
        pattern="^(all|unanswered|correct|partial|incorrect|bookmarked)$",
    ),
    set_id: int | None = Query(default=None, ge=1),
    concept: str | None = None,
    question_type: str | None = Query(
        default=None, pattern="^(single_choice|true_false|short_answer)$"
    ),
    difficulty: str | None = Query(default=None, pattern="^(easy|medium|hard)$"),
    source: str | None = Query(default=None, max_length=512),
    q: str | None = Query(default=None, max_length=200),
    include_third_party: bool = False,
) -> dict:
    return unwrap_service_result(_service(request).export_bank_markdown(
        **_export_filters(state, set_id, concept, question_type, difficulty, source, q),
        include_third_party=include_third_party,
    ))


@router.get("/export/backup")
def export_bank_backup(request: Request) -> dict:
    return unwrap_service_result(_service(request).export_bank_backup())


@router.post("/export/restore")
def restore_bank_backup(body: RestoreBankRequest, request: Request) -> dict:
    return unwrap_service_result(_service(request).restore_bank_backup(body.backup))


@router.get("/sessions/active")
def active_sessions(request: Request, limit: int = 10) -> dict:
    return unwrap_service_result(_service(request).list_active_sessions(limit=max(1, min(limit, 50))))


@router.get("/sessions/{practice_session_id}")
def session_state(practice_session_id: int, request: Request) -> dict:
    result = _service(request).get_session_state(practice_session_id)
    if not result.get("ok"):
        raise APIError(404, "practice_session_not_found", result["error"])
    return {key: value for key, value in result.items() if key != "ok"}


@router.delete("/sessions/{practice_session_id}")
def abandon_session(practice_session_id: int, request: Request) -> dict:
    result = _service(request).abandon_session(practice_session_id)
    if not result.get("ok"):
        raise APIError(404, "practice_session_not_found", result["error"])
    return {key: value for key, value in result.items() if key != "ok"}


@router.post("/answers")
def submit_answer(body: SubmitAnswerRequest, request: Request) -> dict:
    return unwrap_service_result(_service(request).submit_answer(
        session_id=body.practice_session_id,
        question_id=body.question_id,
        answer=body.answer,
    ))


@router.get("/wrong")
def wrong(request: Request, limit: int = 20) -> dict:
    return unwrap_service_result(_service(request).get_wrong_answer_book(limit=limit))


@router.post("/wrong/variant")
def wrong_variant(body: WrongAnswerVariantRequest, request: Request) -> dict:
    return unwrap_service_result(
        _service(request).generate_wrong_answer_variant(body.attempt_id)
    )


@router.get("/weakness")
def weakness(request: Request) -> dict:
    return unwrap_service_result(_service(request).get_weakness_analysis())


class NotesQuizRequest(BaseModel):
    note_ids: list[str] = Field(default_factory=list)
    notes: list[dict] = Field(default_factory=list)
    anchor_ids: list[str] = Field(default_factory=list)
    document_id: str | None = None
    count: int = Field(default=3, ge=1, le=10)
    topic: str | None = ""


@router.post("/from-notes")
def generate_from_notes(body: NotesQuizRequest, request: Request) -> dict:
    return unwrap_service_result(_service(request).generate_from_notes(
        note_ids=body.note_ids,
        notes=body.notes,
        anchor_ids=body.anchor_ids,
        document_id=body.document_id,
        count=body.count,
        topic=body.topic or "",
    ))


@router.get("/stats")
def stats(request: Request) -> dict:
    return unwrap_service_result(_service(request).get_stats())
