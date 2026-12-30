"""出题三阶段管线：Explore → Plan → 逐题生成（W1 E5）。

设计来自参考项目 DeepTutor `deeptutor/agents/question/pipeline.py`（见
docs/Bobodan参考项目调研报告.md 的 D8/D9）：

- **Explore**：先确认资料里确实有可出题的内容。拿不到证据就**明确失败**，
  而不是安静地出 0 道题（用户会以为"生成成功但没题"）。
- **Plan**：一次 LLM 调用给出逐题模板（主题/题型/难度）。模型不可用或输出不可解析时
  用**确定性兜底**，来源如实标注为 `fallback`。
- **Quiz**：逐题生成，**每生成一道就落库并回调一次** —— 这是"每题就绪即渲染"的数据前提；
  某一道失败只跳过它，不影响后面的题。

本模块只管管线与事件；SSE 传输与界面是下一步。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

PLAN_PROMPT_MARKER = "你是出题计划器"

PLAN_PROMPT = PLAN_PROMPT_MARKER + """。请根据末尾的主题与要求，给出逐题模板。

只输出严格 JSON 数组，每项形如：
{{"topic": "这道题考的具体点", "question_type": "single_choice|true_false|short_answer", "difficulty": "easy|medium|hard"}}
不要输出 Markdown 代码块，不要输出解释文字。

---
主题：{topic}
题量：{count}
{extra}"""

_TYPES = ("single_choice", "true_false", "short_answer")


@dataclass(frozen=True)
class PlanItem:
    topic: str
    question_type: str = "single_choice"
    difficulty: str = "medium"


def default_plan(topic: str, count: int) -> list[PlanItem]:
    """确定性兜底计划：题量与题型分布固定，便于测试与离线可用。"""
    total = max(1, int(count))
    base = (topic or "").strip() or "本节内容"
    return [
        PlanItem(
            topic=base,
            question_type=_TYPES[index % len(_TYPES)],
            difficulty="easy" if index == 0 else "medium",
        )
        for index in range(total)
    ]


def _plan_from_payload(payload: Any, *, topic: str, count: int) -> list[PlanItem] | None:
    if not isinstance(payload, list):
        return None
    items: list[PlanItem] = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("topic") or topic or "").strip()
        if not name:
            continue
        question_type = str(entry.get("question_type") or "single_choice").strip()
        difficulty = str(entry.get("difficulty") or "medium").strip()
        items.append(PlanItem(
            topic=name,
            question_type=question_type if question_type in _TYPES else "single_choice",
            difficulty=difficulty if difficulty in {"easy", "medium", "hard"} else "medium",
        ))
    return items[: max(1, int(count))] if items else None


def build_plan(
    topic: str,
    count: int,
    *,
    llm: Any = None,
    weak_concepts: Iterable[str] | None = None,
    outline: Iterable[str] | None = None,
    avoid_stems: Iterable[str] | None = None,
) -> tuple[list[PlanItem], str]:
    """Phase 2：返回 (计划, 来源)。来源是 `llm` 或 `fallback`，不猜。"""
    if llm is None:
        return default_plan(topic, count), "fallback"

    extra_lines: list[str] = []
    outline_items = [str(h).strip() for h in (outline or []) if str(h).strip()][:12]
    if outline_items:
        extra_lines.append(f"资料章节大纲：{' / '.join(outline_items)}")
    weak = [str(name).strip() for name in (weak_concepts or []) if str(name).strip()][:8]
    if weak:
        extra_lines.append(f"优先覆盖这些薄弱点：{'、'.join(weak)}")
    avoid = [str(s).strip() for s in (avoid_stems or []) if str(s).strip()][:10]
    if avoid:
        extra_lines.append(f"避开与这些历史题干重复的角度：{'；'.join(avoid)}")
    extra = ("\n".join(extra_lines) + "\n") if extra_lines else ""
    prompt = PLAN_PROMPT.format(topic=topic, count=count, extra=extra)
    try:
        response = llm.complete([{"role": "user", "content": prompt}])
        raw = response.content if hasattr(response, "content") else str(response)
        # 计划是 JSON **数组** —— 用能解析数组的那个入口（parse_llm_object 只认对象）。
        from core.llm_json import parse_llm_array

        parsed = parse_llm_array(raw)
    except Exception as exc:
        logger.warning("Question plan LLM call failed: %s", exc)
        parsed = None
    items = _plan_from_payload(parsed, topic=topic, count=count) if parsed is not None else None
    if items is None:
        return default_plan(topic, count), "fallback"
    return items, "llm"


def _explore(
    *,
    workspace: str,
    topic: str,
    document_ids: list[str] | None,
    course: str | None = None,
    top_k: int = 8,
    config: dict | None = None,
) -> list[dict]:
    """Phase 1：确认有可出题的原始资料。透传 config / collection='material' / weak_hit 门禁。"""
    try:
        from service.kb_service import KBService

        result = KBService(workspace).search(
            topic,
            course=course,
            top_k=top_k,
            document_ids=list(document_ids) if document_ids else None,
            collection="material",
            config=config,
        )
        if not result.get("ok"):
            return []
        found = list(result.get("results") or [])
        if found and result.get("evidence_status") != "weak_hit":
            return found
        # 与批量出题保持一致：关键词检索未命中或仅弱命中时尝试按选中文档或标题兜底。
        from quiz.generator import QuestionGenerator

        fallback_chunks, _ = QuestionGenerator(workspace, None, config=config)._fallback_documents(
            topic, list(document_ids) if document_ids else None,
        )
        return fallback_chunks or found
    except Exception as exc:
        logger.warning("Explore retrieval failed: %s", exc)
        return []


def _resolve_pipeline_llm(
    llm: Any,
    config: dict | None,
    *,
    provider_name: str | None = None,
    model: str | None = None,
) -> tuple[Any, str | None]:
    if llm is not None:
        return llm, None
    if config is None:
        return None, "未配置可用的 AI 模型，无法逐题生成。"
    try:
        from service.runtime_service import RuntimeService

        return RuntimeService.create_provider(config, provider_name=provider_name, model=model), None
    except Exception as exc:
        logger.warning("Failed to create LLM provider for question pipeline: %s", exc)
        return None, f"当前 AI 模型不可用，无法逐题生成：{exc}"


def run_question_pipeline(
    *,
    workspace: str,
    topic: str,
    count: int = 5,
    llm: Any = None,
    config: dict | None = None,
    provider_name: str | None = None,
    model: str | None = None,
    document_ids: list[str] | None = None,
    course: str | None = None,
    personalization: str = "",
    on_event: Callable[[dict], None] | None = None,
    cancel_token: Any = None,
) -> dict[str, Any]:
    """跑完三阶段；每题就绪即落库并回调。"""
    emit = on_event or (lambda event: None)
    emit({"event": "pipeline_started", "topic": topic, "count": int(count)})

    chunks = _explore(
        workspace=workspace,
        topic=topic,
        document_ids=document_ids,
        course=course,
        config=config,
    )
    if not chunks:
        emit({
            "event": "pipeline_failed",
            "code": "no_evidence",
            "error": "没有找到可用于出题的资料。先放进材料，或换一个更贴近资料的主题。",
        })
        return {
            "ok": False,
            "code": "no_evidence",
            "error": "没有找到可用于出题的资料。先放进材料，或换一个更贴近资料的主题。",
            "question_ids": [],
        }
    emit({"event": "explore_done", "chunks": len(chunks)})

    resolved_llm, llm_error = _resolve_pipeline_llm(
        llm, config, provider_name=provider_name, model=model,
    )
    if resolved_llm is None:
        err_msg = llm_error or "当前 AI 模型不可用，无法逐题生成。"
        emit({"event": "pipeline_failed", "code": "provider_unavailable", "error": err_msg})
        return {
            "ok": False,
            "code": "provider_unavailable",
            "error": err_msg,
            "question_ids": [],
        }

    from quiz.generator import QuestionGenerator
    from quiz.store import QuizStore

    store = QuizStore(workspace)
    historical_stems = store.list_recent_stems(limit=20)
    outline = list(dict.fromkeys(
        str((chunk.get("metadata") or {}).get("heading_text") or "").strip()
        for chunk in chunks
        if str((chunk.get("metadata") or {}).get("heading_text") or "").strip()
    ))
    weak_concepts: list[str] = []
    try:
        weakness_items = store.get_weak_concepts(limit=8) if hasattr(store, "get_weak_concepts") else []
        weak_concepts = [str(w.get("concept") or "") for w in weakness_items if w.get("concept")]
    except Exception:
        weak_concepts = []

    plan, source = build_plan(
        topic,
        count,
        llm=resolved_llm,
        weak_concepts=weak_concepts,
        outline=outline,
        avoid_stems=historical_stems,
    )
    emit({
        "event": "quiz_plan",
        "source": source,
        "plan": [
            {"topic": item.topic, "question_type": item.question_type, "difficulty": item.difficulty}
            for item in plan
        ],
    })

    import threading
    from concurrent.futures import ThreadPoolExecutor, as_completed

    question_ids: list[int] = []
    emitted_stems: list[str] = list(historical_stems)
    state_lock = threading.Lock()
    total = len(plan)

    def _generate_one(index: int, item: PlanItem):
        if cancel_token is not None and cancel_token.is_cancelled():
            return index, item, None, "cancelled"
        try:
            generator = QuestionGenerator(workspace, resolved_llm, config=config)
            generator.personalization_context = personalization or ""
            generator.focus_topic = item.topic
            generator.preferred_type = item.question_type
            generator.preferred_difficulty = item.difficulty
            with state_lock:
                generator.avoid_questions = list(emitted_stems)
            gen_fn = getattr(type(generator), "generate_from_query", None)
            is_unpatched = (
                gen_fn is not None
                and getattr(gen_fn, "__module__", "") == "quiz.generator"
                and getattr(gen_fn, "__qualname__", "") == "QuestionGenerator.generate_from_query"
            )
            if chunks and is_unpatched:
                # Share the explored sorted chunks directly so Q1..QN hit the
                # 100% byte-identical [system + material] KV prefix cache.
                generated = generator.generate_from_chunks(chunks, count=1)
            else:
                generated = generator.generate_from_query(
                    item.topic, course=course, count=1, document_ids=document_ids,
                )
                if not generated and generator.failure_kind == "no_evidence" and chunks:
                    generated = generator.generate_from_chunks(chunks, count=1)
            failure_reason = generator.failure_kind or ""
            return index, item, (generated[0] if generated else None), failure_reason
        except Exception as exc:
            logger.warning("Question %d failed: %s", index, exc)
            return index, item, None, "internal_error"

    # Run sequentially when cancel_token is present (exact mid-question stop) or
    # when total <= 2 (so question 2 always receives question 1's stem for dedup).
    # For larger batches without cancel_token, emit item 0 first to seed stems,
    # then fan out remaining items in bounded parallel (max_workers=3).
    max_workers = 1 if (cancel_token is not None or total <= 2) else min(3, total)
    if max_workers == 1:
        for index, item in enumerate(plan):
            if cancel_token is not None and cancel_token.is_cancelled():
                emit({"event": "pipeline_cancelled", "emitted": len(question_ids), "total": total})
                return {
                    "ok": True,
                    "cancelled": True,
                    "question_ids": question_ids,
                    "plan_source": source,
                }
            _idx, _item, question, failure_reason = _generate_one(index, item)
            if failure_reason == "cancelled":
                emit({"event": "pipeline_cancelled", "emitted": len(question_ids), "total": total})
                return {
                    "ok": True,
                    "cancelled": True,
                    "question_ids": question_ids,
                    "plan_source": source,
                }
            if question is None:
                emit({
                    "event": "quiz_question_failed",
                    "index": index,
                    "total": total,
                    "topic": item.topic,
                    "reason": failure_reason or "generation_failed",
                })
                continue
            question.id = store.add_question(question)
            question_ids.append(question.id)
            emitted_stems.append(question.question)
            emit({
                "event": "quiz_question_emitted",
                "index": index,
                "total": total,
                "question_id": question.id,
                "topic": item.topic,
                "question": {
                    "id": question.id,
                    "type": question.type,
                    "question": question.question,
                    "options": list(question.options or []),
                    "difficulty": getattr(question, "difficulty", "") or "",
                    "concepts": list(getattr(question, "concepts", None) or []),
                },
            })
    else:
        # Warm the provider KV cache and seed emitted_stems with Question 0 synchronously
        # before fanning out Questions 1..N-1 in bounded parallel.
        first_idx, first_item, first_question, first_failure = _generate_one(0, plan[0])
        if first_failure == "cancelled":
            emit({"event": "pipeline_cancelled", "emitted": len(question_ids), "total": total})
            return {
                "ok": True,
                "cancelled": True,
                "question_ids": question_ids,
                "plan_source": source,
            }
        if first_question is None:
            emit({
                "event": "quiz_question_failed",
                "index": first_idx,
                "total": total,
                "topic": first_item.topic,
                "reason": first_failure or "generation_failed",
            })
        else:
            with state_lock:
                first_question.id = store.add_question(first_question)
                question_ids.append(first_question.id)
                emitted_stems.append(first_question.question)
            emit({
                "event": "quiz_question_emitted",
                "index": first_idx,
                "total": total,
                "question_id": first_question.id,
                "topic": first_item.topic,
                "question": {
                    "id": first_question.id,
                    "type": first_question.type,
                    "question": first_question.question,
                    "options": list(first_question.options or []),
                    "difficulty": getattr(first_question, "difficulty", "") or "",
                    "concepts": list(getattr(first_question, "concepts", None) or []),
                },
            })

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_generate_one, i, item) for i, item in enumerate(plan[1:], start=1)]
            for future in as_completed(futures):
                index, item, question, failure_reason = future.result()
                if failure_reason == "cancelled":
                    continue
                if question is None:
                    emit({
                        "event": "quiz_question_failed",
                        "index": index,
                        "total": total,
                        "topic": item.topic,
                        "reason": failure_reason or "generation_failed",
                    })
                    continue
                with state_lock:
                    question.id = store.add_question(question)
                    question_ids.append(question.id)
                    emitted_stems.append(question.question)
                emit({
                    "event": "quiz_question_emitted",
                    "index": index,
                    "total": total,
                    "question_id": question.id,
                    "topic": item.topic,
                    "question": {
                        "id": question.id,
                        "type": question.type,
                        "question": question.question,
                        "options": list(question.options or []),
                        "difficulty": getattr(question, "difficulty", "") or "",
                        "concepts": list(getattr(question, "concepts", None) or []),
                    },
                })
        if cancel_token is not None and cancel_token.is_cancelled():
            emit({"event": "pipeline_cancelled", "emitted": len(question_ids), "total": total})
            return {
                "ok": True,
                "cancelled": True,
                "question_ids": question_ids,
                "plan_source": source,
            }

    if not question_ids:
        err_msg = "逐题生成未能产出有效题目，请检查模型配置或换一个更贴近资料的主题后重试。"
        emit({"event": "pipeline_failed", "code": "generation_failed", "error": err_msg})
        return {
            "ok": False,
            "code": "generation_failed",
            "error": err_msg,
            "question_ids": [],
            "plan_source": source,
            "failed": total,
        }

    emit({"event": "pipeline_done", "question_ids": question_ids, "total": total})
    return {
        "ok": True,
        "cancelled": False,
        "question_ids": question_ids,
        "plan_source": source,
        "failed": total - len(question_ids),
    }
