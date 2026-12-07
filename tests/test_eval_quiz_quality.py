"""Deterministic tests for W1-QUALITY-01 evaluation script & datasets."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from scripts._eval_common import BudgetExceededError, BudgetGuard, load_jsonl
from scripts.eval_quiz_quality import (
    DEFAULT_GRADING_CASES,
    DEFAULT_TOPICS_CASES,
    compute_grading_metrics,
    export_review_markdown,
    format_generation_report,
    format_grading_report,
    format_review_score_report,
    run_generation_eval,
    run_grading_eval,
    score_human_review,
)


def test_curated_datasets_are_well_formed_and_balanced():
    grading = load_jsonl(DEFAULT_GRADING_CASES)
    assert len(grading) == 90
    counts = Counter(r["expected_verdict"] for r in grading)
    assert counts == {"correct": 30, "partial": 30, "incorrect": 30}
    domain_counts = Counter(r["domain"] for r in grading)
    assert len(domain_counts) == 6
    assert all(v == 15 for v in domain_counts.values())

    topics = load_jsonl(DEFAULT_TOPICS_CASES)
    assert len(topics) == 24
    assert sum(1 for t in topics if t.get("expect_no_evidence")) == 4
    assert sum(1 for t in topics if not t.get("expect_no_evidence")) == 20


def test_budget_guard_enforces_max_calls(scripted_provider):
    scripted_provider.queue("first", "second", "third")
    guarded = BudgetGuard(scripted_provider, max_calls=2)
    assert guarded.complete([]).content == "first"
    assert guarded.complete([]).content == "second"
    with pytest.raises(BudgetExceededError):
        guarded.complete([])
    summary = guarded.usage_summary()
    assert summary["calls"] == 2
    assert summary["max_calls"] == 2


def test_grading_eval_heuristic_mode_and_markdown_output():
    cases = load_jsonl(DEFAULT_GRADING_CASES)
    records = run_grading_eval(cases, llm_provider=None)
    assert len(records) == 90
    report = compute_grading_metrics(records, mode="heuristic")
    assert report["total"] == 90
    assert report["evaluated"] == 90
    assert report["error_count"] == 0
    md = format_grading_report(report, fmt="markdown")
    assert "3×3 混淆矩阵" in md
    assert "Macro-F1" in md


def test_grading_eval_llm_mode_with_scripted_provider_and_checkpoint(scripted_provider, tmp_path):
    cases = load_jsonl(DEFAULT_GRADING_CASES)[:3]
    scripted_provider.queue(
        json.dumps({"verdict": "correct", "feedback": "完全正确"}),
        json.dumps({"verdict": "partial", "feedback": "缺少部分要点"}),
        "not json at all",
        "still not json",
    )
    ckpt = tmp_path / "grading_ckpt.jsonl"
    guarded = BudgetGuard(scripted_provider, max_calls=10)
    records = run_grading_eval(cases, llm_provider=guarded, checkpoint_path=ckpt)
    assert [r["predicted_verdict"] for r in records] == ["correct", "partial", "error"]

    report = compute_grading_metrics(records, mode="llm", usage=guarded.usage_summary())
    assert report["evaluated"] == 2
    assert report["error_count"] == 1
    assert report["usage"]["calls"] == 4

    # Resuming from checkpoint skips the 2 completed cases and only retries the error case.
    scripted_provider.queue(json.dumps({"verdict": "incorrect", "feedback": "核心结论错误"}))
    resumed = run_grading_eval(cases, llm_provider=guarded, checkpoint_path=ckpt)
    assert [r["predicted_verdict"] for r in resumed] == ["correct", "partial", "incorrect"]


def test_generation_eval_source_binding_no_evidence_and_review_export(scripted_provider, tmp_path):
    topics = [
        {
            "id": "qt-ok",
            "topic": "Dijkstra 算法非负权约束",
            "count": 1,
            "course": None,
            "expect_no_evidence": False,
            "expect_source_substr": "algo",
        },
        {
            "id": "qt-miss",
            "topic": "胰腺炎血清淀粉酶临床诊断标准",
            "count": 1,
            "course": None,
            "expect_no_evidence": True,
            "expect_source_substr": "",
        },
    ]

    plan_json = json.dumps([
        {"topic": "Dijkstra 非负权边", "question_type": "single_choice", "difficulty": "easy"}
    ], ensure_ascii=False)
    question_json = json.dumps([
        {
            "type": "single_choice",
            "question": "Dijkstra 算法要求图中的边权满足什么条件？",
            "options": ["A. 非负实数", "B. 必须为负", "C. 只能是整数", "D. 无限制"],
            "answer": "A",
            "explanation": "原文明确要求边权为非负实数。",
            "concepts": ["Dijkstra 算法"],
            "difficulty": "easy",
            "source_ids": ["S1"],
        }
    ], ensure_ascii=False)
    scripted_provider.queue(plan_json, question_json)

    guarded = BudgetGuard(scripted_provider, max_calls=10)
    summary, review_rows = run_generation_eval(topics, llm_provider=guarded)

    assert summary["in_scope_requested"] == 1
    assert summary["in_scope_emitted"] == 1
    assert summary["schema_valid_rate"] == 1.0
    assert summary["source_bound_rate"] == 1.0
    assert summary["expected_source_match_rate"] == 1.0
    assert summary["no_evidence_total"] == 1
    assert summary["no_evidence_refusal_rate"] == 1.0
    assert "成题率" in format_generation_report(summary, fmt="markdown")

    assert len(review_rows) == 1
    assert review_rows[0]["source_excerpts"]
    md_path = tmp_path / "review.md"
    export_review_markdown(review_rows, md_path)
    assert "Dijkstra" in md_path.read_text(encoding="utf-8")

    # Simulate human completion & aggregation
    review_rows[0].update({
        "review_status": "reviewed",
        "stem_clear": True,
        "answer_valid": True,
        "distractors_plausible": True,
        "source_faithful": True,
        "explanation_clear": True,
    })
    scored = score_human_review(review_rows)
    assert scored["reviewed"] == 1
    assert scored["usable_rate"] == 1.0
    assert "综合可用率" in format_review_score_report(scored, fmt="markdown")


def test_prompts_keep_static_prefix_first_and_budget_tracks_cache(scripted_provider):
    from quiz.evaluator import GRADING_PROMPT
    from quiz.generator import QUESTION_GENERATION_PROMPT
    from quiz.pipeline import PLAN_PROMPT, PLAN_PROMPT_MARKER

    assert GRADING_PROMPT.index("{question}") > 120
    assert PLAN_PROMPT.startswith(PLAN_PROMPT_MARKER)
    assert PLAN_PROMPT.index("{topic}") > 80
    assert QUESTION_GENERATION_PROMPT.index("{count}") > 250

    from providers.types import LLMResponse

    scripted_provider.queue(
        LLMResponse(
            content="ok1",
            usage={"input_tokens": 1000, "output_tokens": 50, "cache_read_tokens": 800, "cache_miss_tokens": 200},
        ),
        LLMResponse(
            content="ok2",
            usage={"input_tokens": 1000, "output_tokens": 50, "cache_read_tokens": 900, "cache_miss_tokens": 100},
        ),
    )
    guarded = BudgetGuard(scripted_provider, max_calls=5)
    guarded.complete([])
    guarded.complete([])
    summary = guarded.usage_summary()
    assert summary["cache_read_tokens"] == 1700
    assert summary["cache_miss_tokens"] == 300
    assert summary["cache_hit_rate"] == 0.85
