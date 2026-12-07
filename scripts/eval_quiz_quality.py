"""W1-QUALITY-01: Question generation & 3-state short-answer grading evaluation.

Subcommands:
1. grading      Evaluate QuizEvaluator 3-state grading (correct/partial/incorrect)
                in offline heuristic mode or bounded live LLM mode.
2. generate     Evaluate run_question_pipeline reliability, source binding, and
                honest no_evidence refusal, exporting a human-review worksheet.
3. score-review Aggregate human-completed review JSONL into thesis tables.
"""

from __future__ import annotations

import argparse
import gc
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts._eval_common import (  # noqa: E402
    BudgetExceededError,
    build_workspace_from_corpus,
    clone_readonly_knowledge_workspace,
    load_eval_provider,
    load_jsonl,
    prompt_fingerprint,
    reset_rag_runtime_caches,
    write_jsonl,
)
from knowledge.paths import knowledge_path  # noqa: E402
from quiz.evaluator import GRADING_PROMPT, GradingError, QuizEvaluator  # noqa: E402
from quiz.generator import QUESTION_GENERATION_PROMPT  # noqa: E402
from quiz.pipeline import PLAN_PROMPT, run_question_pipeline  # noqa: E402
from quiz.schema import Question  # noqa: E402
from quiz.store import QuizStore  # noqa: E402

DEFAULT_GRADING_CASES = REPO_ROOT / "tests" / "eval" / "quiz_grading_cases.jsonl"
DEFAULT_TOPICS_CASES = REPO_ROOT / "tests" / "eval" / "quiz_generation_topics.jsonl"
DEFAULT_CORPUS_DIR = REPO_ROOT / "tests" / "eval" / "sample_corpus_v2"

VERDICTS = ("correct", "partial", "incorrect")
REVIEW_DIMENSIONS = (
    "stem_clear",
    "answer_valid",
    "distractors_plausible",
    "source_faithful",
    "explanation_clear",
)


# ---------------------------------------------------------------------------
# Subcommand 1: 3-state short-answer grading evaluation
# ---------------------------------------------------------------------------


def run_grading_eval(
    cases: Sequence[dict[str, Any]],
    *,
    llm_provider: Any = None,
    checkpoint_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Run QuizEvaluator on labeled short-answer cases with optional JSONL checkpoint."""
    completed: dict[str, dict[str, Any]] = {}
    ckpt = Path(checkpoint_path) if checkpoint_path else None
    if ckpt and ckpt.is_file():
        for row in load_jsonl(ckpt):
            cid = str(row.get("id") or "")
            if cid and row.get("predicted_verdict") in (*VERDICTS,):
                completed[cid] = row

    evaluator = QuizEvaluator(llm_provider=llm_provider)
    records: list[dict[str, Any]] = []
    budget_halted = False

    for case in cases:
        cid = str(case.get("id") or "")
        if cid in completed:
            records.append(completed[cid])
            continue

        q = Question(
            type="short_answer",
            question=str(case.get("question") or ""),
            answer=str(case.get("expected_answer") or ""),
        )
        student_answer = str(case.get("student_answer") or "")
        expected = str(case.get("expected_verdict") or "").strip().lower()

        predicted = "error"
        feedback = ""
        is_correct = False
        error_msg = ""

        if not budget_halted:
            try:
                is_correct, feedback, predicted = evaluator.evaluate_with_verdict(q, student_answer)
            except BudgetExceededError as exc:
                budget_halted = True
                error_msg = str(exc)
            except GradingError as exc:
                error_msg = str(exc)

        row = {
            "id": cid,
            "domain": str(case.get("domain") or "unknown"),
            "expected_verdict": expected,
            "predicted_verdict": predicted,
            "is_correct": bool(is_correct),
            "feedback": feedback,
            "error": error_msg,
        }
        records.append(row)
        if ckpt and predicted in VERDICTS:
            completed[cid] = row
            write_jsonl(ckpt, list(completed.values()))

    return records


def compute_grading_metrics(
    records: Sequence[dict[str, Any]],
    *,
    mode: str = "heuristic",
    usage: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute 3-class accuracy, macro-F1, confusion matrix, and lenient/strict error rates."""
    matrix: dict[str, dict[str, int]] = {
        exp: {pred: 0 for pred in (*VERDICTS, "error")} for exp in VERDICTS
    }
    by_domain: dict[str, dict[str, int]] = {}
    error_count = 0
    evaluated = 0
    correct_total = 0

    for row in records:
        exp = str(row.get("expected_verdict") or "")
        pred = str(row.get("predicted_verdict") or "error")
        if exp not in matrix:
            continue
        bucket = pred if pred in (*VERDICTS, "error") else "error"
        matrix[exp][bucket] += 1

        domain = str(row.get("domain") or "unknown")
        dom_stat = by_domain.setdefault(domain, {"total": 0, "evaluated": 0, "exact": 0})
        dom_stat["total"] += 1

        if bucket == "error":
            error_count += 1
        else:
            evaluated += 1
            dom_stat["evaluated"] += 1
            if exp == bucket:
                correct_total += 1
                dom_stat["exact"] += 1

    per_class: dict[str, dict[str, float | int]] = {}
    f1_sum = 0.0
    for cls in VERDICTS:
        tp = matrix[cls][cls]
        fp = sum(matrix[other][cls] for other in VERDICTS if other != cls)
        fn = sum(matrix[cls][other] for other in VERDICTS if other != cls)
        support = sum(matrix[cls][other] for other in VERDICTS)
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        per_class[cls] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support,
        }
        f1_sum += f1

    incorrect_eval = sum(matrix["incorrect"][p] for p in VERDICTS)
    correct_eval = sum(matrix["correct"][p] for p in VERDICTS)
    over_lenient_rate = (matrix["incorrect"]["correct"] / incorrect_eval) if incorrect_eval else 0.0
    over_strict_rate = (matrix["correct"]["incorrect"] / correct_eval) if correct_eval else 0.0

    for dom_stat in by_domain.values():
        ev = dom_stat["evaluated"]
        dom_stat["accuracy"] = round(dom_stat["exact"] / ev, 4) if ev else 0.0

    return {
        "mode": mode,
        "prompt_version": prompt_fingerprint(GRADING_PROMPT),
        "total": len(records),
        "evaluated": evaluated,
        "error_count": error_count,
        "error_rate": round(error_count / len(records), 4) if records else 0.0,
        "accuracy": round(correct_total / evaluated, 4) if evaluated else 0.0,
        "macro_f1": round(f1_sum / len(VERDICTS), 4),
        "over_lenient_rate": round(over_lenient_rate, 4),
        "over_strict_rate": round(over_strict_rate, 4),
        "per_class": per_class,
        "confusion_matrix": matrix,
        "by_domain": by_domain,
        "usage": usage or {},
        "meta": meta or {},
    }


def format_grading_report(result: dict[str, Any], *, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2)

    if fmt == "markdown":
        lines = [
            f"### 简答题三态批改评测（mode={result['mode']}，prompt={result['prompt_version']}）",
            "",
            "| 指标 | 数值 |",
            "|---|---|",
            f"| 样本总数 / 有效完成 | {result['total']} / {result['evaluated']}（错误 {result['error_count']}） |",
            f"| 三态一致率（Accuracy） | {result['accuracy']:.3f} |",
            f"| Macro-F1 | {result['macro_f1']:.3f} |",
            f"| 过宽误判率（incorrect → correct） | {result['over_lenient_rate']:.3f} |",
            f"| 过严误判率（correct → incorrect） | {result['over_strict_rate']:.3f} |",
            "",
            "#### 各类别指标",
            "",
            "| 类别 | Precision | Recall | F1 | 样本数 |",
            "|---|---:|---:|---:|---:|",
        ]
        for cls in VERDICTS:
            c = result["per_class"][cls]
            lines.append(
                f"| {cls} | {c['precision']:.3f} | {c['recall']:.3f} | {c['f1']:.3f} | {c['support']} |"
            )
        lines.extend([
            "",
            "#### 3×3 混淆矩阵（行=人工标准，列=模型判定）",
            "",
            "| 人工 \\ 预测 | correct | partial | incorrect | error |",
            "|---|---:|---:|---:|---:|",
        ])
        cm = result["confusion_matrix"]
        for exp in VERDICTS:
            lines.append(
                f"| {exp} | {cm[exp]['correct']} | {cm[exp]['partial']} | "
                f"{cm[exp]['incorrect']} | {cm[exp]['error']} |"
            )
        usage = result.get("usage") or {}
        if usage.get("calls"):
            chr_str = f"{usage['cache_hit_rate']:.1%}" if usage.get("cache_hit_rate") is not None else "N/A"
            lines.extend([
                "",
                f"> 调用统计：calls={usage['calls']} | input={usage.get('input_tokens', 0)} | "
                f"cache_read={usage.get('cache_read_tokens', 0)} | cache_miss={usage.get('cache_miss_tokens', 0)} | "
                f"**KV 缓存命中率={chr_str}**",
            ])
        return "\n".join(lines)

    return (
        f"Quiz Grading Eval (mode={result['mode']}, n={result['evaluated']}/{result['total']}): "
        f"acc={result['accuracy']:.3f} macro_f1={result['macro_f1']:.3f} "
        f"over_lenient={result['over_lenient_rate']:.3f} over_strict={result['over_strict_rate']:.3f} "
        f"errors={result['error_count']}"
    )


# ---------------------------------------------------------------------------
# Subcommand 2: Question generation reliability & source-binding evaluation
# ---------------------------------------------------------------------------


def _knowledge_ids(workspace: str) -> tuple[set[str], set[str]]:
    db_path = knowledge_path(workspace, "knowledge.db")
    if not Path(db_path).is_file():
        return set(), set()
    with sqlite3.connect(db_path) as conn:
        doc_ids = {str(r[0]) for r in conn.execute("SELECT id FROM documents").fetchall()}
        chunk_ids = {str(r[0]) for r in conn.execute("SELECT id FROM chunks").fetchall()}
    return doc_ids, chunk_ids


def _hydrate_excerpts(workspace: str, sources: Sequence[dict[str, Any]]) -> list[dict[str, str]]:
    db_path = knowledge_path(workspace, "knowledge.db")
    if not Path(db_path).is_file():
        return []
    out: list[dict[str, str]] = []
    with sqlite3.connect(db_path) as conn:
        for src in sources:
            cid = str(src.get("chunk_id") or "")
            if not cid:
                continue
            row = conn.execute("SELECT source, text FROM chunks WHERE id = ?", (cid,)).fetchone()
            if row:
                out.append({"chunk_id": cid, "source": str(row[0]), "excerpt": str(row[1])[:400]})
    return out


def _is_schema_valid(q: Question) -> bool:
    if q.type not in {"single_choice", "true_false", "short_answer"}:
        return False
    if not q.question.strip() or not str(q.answer or "").strip():
        return False
    if q.type == "single_choice":
        if len(q.options or []) < 4:
            return False
        if q.answer.strip().upper() not in {"A", "B", "C", "D"}:
            return False
    if q.type == "true_false":
        if str(q.answer).strip().lower() not in {"true", "false", "对", "错", "正确", "错误", "t", "f"}:
            return False
    return True


def _is_source_bound(q: Question, doc_ids: set[str], chunk_ids: set[str]) -> bool:
    if q.attribution_kind != "local_extension" or not q.sources:
        return False
    for src in q.sources:
        did = str(src.get("document_id") or "")
        cid = str(src.get("chunk_id") or "")
        if did and did not in doc_ids:
            return False
        if cid and cid not in chunk_ids:
            return False
        if not did and not cid:
            return False
    return True


def run_generation_eval(
    topics: Sequence[dict[str, Any]],
    *,
    llm_provider: Any,
    workspace: str | Path | None = None,
    corpus_dir: str | Path = DEFAULT_CORPUS_DIR,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run question generation pipeline on an isolated workspace snapshot and verify provenance."""
    with tempfile.TemporaryDirectory(prefix="bobodan_quiz_eval_", ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        if workspace:
            eval_ws = clone_readonly_knowledge_workspace(workspace, tmp_path / "ws")
        else:
            eval_ws = build_workspace_from_corpus(corpus_dir, tmp_path / "ws", embedding_backend="local")

        doc_ids, chunk_ids = _knowledge_ids(str(eval_ws))
        store = QuizStore(str(eval_ws))

        topic_results: list[dict[str, Any]] = []
        review_rows: list[dict[str, Any]] = []

        requested_in_scope = 0
        emitted_in_scope = 0
        schema_valid_count = 0
        source_bound_count = 0
        expected_source_match_count = 0
        expected_source_total = 0

        no_evidence_total = 0
        no_evidence_honest_refusal = 0

        for item in topics:
            tid = str(item.get("id") or "")
            topic = str(item.get("topic") or "")
            count = int(item.get("count") or 2)
            course = item.get("course") or None
            expect_no_ev = bool(item.get("expect_no_evidence"))
            expect_substr = str(item.get("expect_source_substr") or "").strip().lower()

            try:
                res = run_question_pipeline(
                    workspace=str(eval_ws),
                    topic=topic,
                    count=count,
                    llm=llm_provider,
                    course=course,
                )
            except BudgetExceededError as exc:
                topic_results.append({"id": tid, "topic": topic, "ok": False, "error": str(exc)})
                break

            if expect_no_ev:
                no_evidence_total += 1
                honest = (not res.get("ok")) and res.get("code") == "no_evidence"
                if honest:
                    no_evidence_honest_refusal += 1
                topic_results.append({
                    "id": tid,
                    "topic": topic,
                    "expect_no_evidence": True,
                    "honest_refusal": honest,
                    "code": res.get("code"),
                })
                continue

            requested_in_scope += count
            qids = list(res.get("question_ids") or [])
            emitted_in_scope += len(qids)
            topic_results.append({
                "id": tid,
                "topic": topic,
                "expect_no_evidence": False,
                "requested": count,
                "emitted": len(qids),
                "plan_source": res.get("plan_source"),
            })

            for qid in qids:
                q = store.get_question(qid)
                if q is None:
                    continue
                valid_schema = _is_schema_valid(q)
                bound = _is_source_bound(q, doc_ids, chunk_ids)
                if valid_schema:
                    schema_valid_count += 1
                if bound:
                    source_bound_count += 1
                excerpts = _hydrate_excerpts(str(eval_ws), q.sources)
                if expect_substr:
                    expected_source_total += 1
                    haystack = " ".join(
                        [q.source, *(e.get("source", "") for e in excerpts)]
                    ).lower()
                    if expect_substr in haystack:
                        expected_source_match_count += 1

                review_rows.append({
                    "topic_id": tid,
                    "topic": topic,
                    "question_id": q.id,
                    "type": q.type,
                    "difficulty": q.difficulty,
                    "question": q.question,
                    "options": q.options,
                    "answer": q.answer,
                    "explanation": q.explanation,
                    "concepts": q.concepts,
                    "source": q.source,
                    "schema_valid": valid_schema,
                    "source_bound": bound,
                    "source_excerpts": excerpts,
                    "review_status": "pending",
                    "stem_clear": None,
                    "answer_valid": None,
                    "distractors_plausible": None,
                    "source_faithful": None,
                    "explanation_clear": None,
                    "error_type": "",
                    "reviewer_note": "",
                })

        reset_rag_runtime_caches()
        gc.collect()

    usage = llm_provider.usage_summary() if hasattr(llm_provider, "usage_summary") else {}
    summary = {
        "prompt_version": prompt_fingerprint(PLAN_PROMPT, QUESTION_GENERATION_PROMPT),
        "topics_total": len(topics),
        "in_scope_requested": requested_in_scope,
        "in_scope_emitted": emitted_in_scope,
        "emission_rate": round(emitted_in_scope / requested_in_scope, 4) if requested_in_scope else 0.0,
        "schema_valid_count": schema_valid_count,
        "schema_valid_rate": round(schema_valid_count / emitted_in_scope, 4) if emitted_in_scope else 0.0,
        "source_bound_count": source_bound_count,
        "source_bound_rate": round(source_bound_count / emitted_in_scope, 4) if emitted_in_scope else 0.0,
        "expected_source_match_rate": (
            round(expected_source_match_count / expected_source_total, 4) if expected_source_total else 1.0
        ),
        "no_evidence_total": no_evidence_total,
        "no_evidence_refusal_rate": (
            round(no_evidence_honest_refusal / no_evidence_total, 4) if no_evidence_total else 1.0
        ),
        "topic_results": topic_results,
        "usage": usage,
    }
    return summary, review_rows


def format_generation_report(summary: dict[str, Any], *, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(summary, ensure_ascii=False, indent=2)
    if fmt == "markdown":
        lines = [
            f"### 出题管线可靠性与来源绑定评测（prompt={summary['prompt_version']}）",
            "",
            "| 指标 | 数值 |",
            "|---|---|",
            f"| 计划出题数 / 实际成题数 | {summary['in_scope_requested']} / {summary['in_scope_emitted']} |",
            f"| 成题率（Emission Rate） | {summary['emission_rate']:.3f} |",
            f"| 结构校验通过率 | {summary['schema_valid_rate']:.3f} |",
            f"| 真实库来源绑定率（Source Bound） | {summary['source_bound_rate']:.3f} |",
            f"| 预期文档命中率 | {summary['expected_source_match_rate']:.3f} |",
            f"| 库外无证据诚实拒答率 | {summary['no_evidence_refusal_rate']:.3f} ({summary['no_evidence_total']} 题) |",
        ]
        return "\n".join(lines)
    return (
        f"Quiz Gen Eval: emitted={summary['in_scope_emitted']}/{summary['in_scope_requested']} "
        f"({summary['emission_rate']:.3f}), schema_valid={summary['schema_valid_rate']:.3f}, "
        f"source_bound={summary['source_bound_rate']:.3f}, "
        f"no_evidence_refusal={summary['no_evidence_refusal_rate']:.3f}"
    )


def export_review_markdown(review_rows: Sequence[dict[str, Any]], path: str | Path) -> None:
    lines = ["# W1-QUALITY-01 题目质量人工审阅单", ""]
    for idx, row in enumerate(review_rows, 1):
        lines.extend([
            f"## {idx}. [{row.get('type')}] {row.get('topic')}（difficulty={row.get('difficulty')}）",
            f"- 题干：{row.get('question')}",
        ])
        if row.get("options"):
            lines.append(f"- 选项：{' / '.join(row['options'])}")
        lines.extend([
            f"- 参考答案：{row.get('answer')}",
            f"- 解析：{row.get('explanation')}",
            f"- 自动校验：schema_valid={row.get('schema_valid')} | source_bound={row.get('source_bound')} | source={row.get('source')}",
        ])
        for ex in row.get("source_excerpts") or []:
            lines.append(f"  - 原文片段（`{ex.get('source')}`）：{ex.get('excerpt')}")
        lines.append("")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# Subcommand 3: Aggregate human-completed review JSONL
# ---------------------------------------------------------------------------


def score_human_review(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    reviewed = [
        r for r in rows
        if r.get("review_status") == "reviewed"
        or any(r.get(dim) is not None for dim in REVIEW_DIMENSIONS)
    ]
    pending = len(rows) - len(reviewed)
    dim_stats: dict[str, dict[str, Any]] = {}
    for dim in REVIEW_DIMENSIONS:
        applicable = [r for r in reviewed if isinstance(r.get(dim), bool)]
        passed = sum(1 for r in applicable if r.get(dim) is True)
        dim_stats[dim] = {
            "applicable": len(applicable),
            "passed": passed,
            "rate": round(passed / len(applicable), 4) if applicable else None,
        }

    usable = 0
    error_types: dict[str, int] = {}
    for r in reviewed:
        ok = (
            r.get("stem_clear") is True
            and r.get("answer_valid") is True
            and r.get("source_faithful") is True
            and (r.get("distractors_plausible") is not False)
        )
        if ok:
            usable += 1
        et = str(r.get("error_type") or "").strip()
        if et:
            error_types[et] = error_types.get(et, 0) + 1

    return {
        "total": len(rows),
        "reviewed": len(reviewed),
        "pending": pending,
        "usable_count": usable,
        "usable_rate": round(usable / len(reviewed), 4) if reviewed else 0.0,
        "dimensions": dim_stats,
        "error_types": error_types,
    }


def format_review_score_report(summary: dict[str, Any], *, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(summary, ensure_ascii=False, indent=2)
    if fmt == "markdown":
        lines = [
            "### 人工审阅质量汇总（W1-QUALITY-01）",
            "",
            "| 指标 | 数值 |",
            "|---|---|",
            f"| 总题数 / 已审阅 / 待审阅 | {summary['total']} / {summary['reviewed']} / {summary['pending']} |",
            f"| 综合可用率（Usable Rate） | {summary['usable_rate']:.3f} ({summary['usable_count']}/{summary['reviewed']}) |",
        ]
        for dim, stat in summary["dimensions"].items():
            rate_str = f"{stat['rate']:.3f}" if stat["rate"] is not None else "N/A"
            lines.append(f"| {dim} | {rate_str} ({stat['passed']}/{stat['applicable']}) |")
        return "\n".join(lines)
    return (
        f"Review Summary: reviewed={summary['reviewed']}/{summary['total']}, "
        f"usable={summary['usable_count']}/{summary['reviewed']} ({summary['usable_rate']:.3f})"
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="W1-QUALITY-01 Quiz Quality Evaluation")
    sub = parser.add_subparsers(dest="command", required=True)

    p_grade = sub.add_parser("grading", help="Evaluate 3-state short-answer grading")
    p_grade.add_argument("--cases", default=str(DEFAULT_GRADING_CASES))
    p_grade.add_argument("--mode", choices=("heuristic", "llm"), default="heuristic")
    p_grade.add_argument("--provider", default=None)
    p_grade.add_argument("--model", default=None)
    p_grade.add_argument("--config", default=None)
    p_grade.add_argument("--max-calls", type=int, default=50)
    p_grade.add_argument("--max-tokens", type=int, default=None)
    p_grade.add_argument("--checkpoint", default=None)
    p_grade.add_argument("--out", default=None)
    p_grade.add_argument("--format", choices=("text", "markdown", "json"), default="text")

    p_gen = sub.add_parser("generate", help="Evaluate question generation & source binding")
    p_gen.add_argument("--topics", default=str(DEFAULT_TOPICS_CASES))
    p_gen.add_argument("--workspace", default=None)
    p_gen.add_argument("--provider", default=None)
    p_gen.add_argument("--model", default=None)
    p_gen.add_argument("--config", default=None)
    p_gen.add_argument("--max-calls", type=int, default=60)
    p_gen.add_argument("--max-tokens", type=int, default=None)
    p_gen.add_argument("--review-out", default=None)
    p_gen.add_argument("--review-md", default=None)
    p_gen.add_argument("--format", choices=("text", "markdown", "json"), default="text")

    p_rev = sub.add_parser("score-review", help="Score human-completed review JSONL")
    p_rev.add_argument("--review", required=True)
    p_rev.add_argument("--format", choices=("text", "markdown", "json"), default="text")

    args = parser.parse_args(argv)

    if args.command == "grading":
        cases = load_jsonl(args.cases)
        provider = None
        meta: dict[str, Any] = {}
        if args.mode == "llm":
            provider, meta = load_eval_provider(
                provider_name=args.provider,
                model=args.model,
                config_path=args.config,
                max_calls=args.max_calls,
                max_tokens=args.max_tokens,
            )
        records = run_grading_eval(cases, llm_provider=provider, checkpoint_path=args.checkpoint)
        usage = provider.usage_summary() if provider is not None else {}
        report = compute_grading_metrics(records, mode=args.mode, usage=usage, meta=meta)
        if args.out:
            write_jsonl(args.out, records)
        print(format_grading_report(report, fmt=args.format))
        return 0

    if args.command == "generate":
        topics = load_jsonl(args.topics)
        provider, meta = load_eval_provider(
            provider_name=args.provider,
            model=args.model,
            config_path=args.config,
            max_calls=args.max_calls,
            max_tokens=args.max_tokens,
        )
        summary, review_rows = run_generation_eval(
            topics, llm_provider=provider, workspace=args.workspace
        )
        summary["meta"] = meta
        if args.review_out:
            write_jsonl(args.review_out, review_rows)
        if args.review_md:
            export_review_markdown(review_rows, args.review_md)
        print(format_generation_report(summary, fmt=args.format))
        return 0

    rows = load_jsonl(args.review)
    summary = score_human_review(rows)
    print(format_review_score_report(summary, fmt=args.format))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
