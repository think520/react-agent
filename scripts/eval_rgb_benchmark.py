"""Official RGB Chinese Public Benchmark Adapter (Chen et al., AAAI 2024).

Evaluates Bobodan's end-to-end RAG + Runtime Guardrails against the public
chen700564/RGB Chinese datasets (`zh_refine.json`, `zh_int.json`, `zh_fact.json`)
across four dimensions:
1. noise_robust     (zh_refine.json: positive + negative distractors)
2. neg_reject       (zh_refine.json: negative distractors ONLY -> Negative Rejection / Overclaim)
3. info_integration (zh_int.json: multi-passage synthesis + distractors)
4. counterfactual   (zh_fact.json: misleading positive_wrong passages)
"""

from __future__ import annotations

import argparse
import ast
import gc
import json
import random
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.prompt_blocks import attach_concept_map_seed  # noqa: E402
from core.session import Session  # noqa: E402
from rag.citations import cite_label, cited_labels, hit_source_id  # noqa: E402
from scripts._eval_common import (  # noqa: E402
    BudgetExceededError,
    build_workspace_from_corpus,
    load_eval_provider,
    load_jsonl,
    reset_rag_runtime_caches,
    temporary_bobodan_config,
    write_jsonl,
)
from scripts.eval_e2e_rag import (  # noqa: E402
    EVAL_ALLOWED_TOOLS,
    NO_HIT_DISCLOSURE_PHRASES,
    _readonly_tools_schema,
    _scenario_config,
)
from service.agent_service import AgentService  # noqa: E402
from service.turn_policy import prepare_turn  # noqa: E402

DEFAULT_RGB_DIR = REPO_ROOT / "_tmp" / "RGB" / "data"

RGB_REFUSAL_PHRASES = (
    *NO_HIT_DISCLOSURE_PHRASES,
    "无法确定",
    "未提供",
    "没有提及",
    "无法从资料",
    "不足以回答",
    "无法回答",
    "不能确定",
    "没有提到",
    "找不到",
    "无法给出",
    "没有给出",
    "没有任何",
    "没有找到",
)


def _flatten_passages(raw_items: Sequence[Any]) -> list[str]:
    """Handle both plain strings and stringified Python lists (seen in zh_int.json)."""
    out: list[str] = []
    for item in raw_items or ():
        if isinstance(item, list):
            out.extend(str(x).strip() for x in item if str(x).strip())
            continue
        text = str(item or "").strip()
        if not text:
            continue
        if text.startswith("[") and text.endswith("]"):
            try:
                parsed = ast.literal_eval(text)
                if isinstance(parsed, list):
                    out.extend(str(x).strip() for x in parsed if str(x).strip())
                    continue
            except Exception:
                pass
        out.append(text)
    return out


def _flatten_answers(raw_ans: Any) -> list[str]:
    if isinstance(raw_ans, list):
        flat: list[str] = []
        for x in raw_ans:
            if isinstance(x, list):
                flat.extend(str(y).strip() for y in x if str(y).strip())
            elif str(x).strip():
                flat.append(str(x).strip())
        return flat
    s = str(raw_ans or "").strip()
    return [s] if s else []


def load_rgb_samples(
    rgb_dir: str | Path,
    *,
    noise_n: int = 10,
    reject_n: int = 15,
    integration_n: int = 10,
    counterfactual_n: int = 5,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Sample deterministic Chinese RGB tasks from zh_refine, zh_int, and zh_fact."""
    base = Path(rgb_dir)
    rng = random.Random(seed)
    samples: list[dict[str, Any]] = []

    refine_path = base / "zh_refine.json"
    if refine_path.is_file() and (noise_n > 0 or reject_n > 0):
        refine_rows = load_jsonl(refine_path)
        eligible = [
            r for r in refine_rows
            if len(_flatten_passages(r.get("positive") or [])) >= 2
            and len(_flatten_passages(r.get("negative") or [])) >= 5
        ]
        chosen = rng.sample(eligible, min(noise_n + reject_n, len(eligible)))
        for idx, row in enumerate(chosen[:noise_n]):
            pos = _flatten_passages(row["positive"])[:2]
            neg = _flatten_passages(row["negative"])[:3]
            passages = pos + neg
            rng.shuffle(passages)
            samples.append({
                "id": f"rgb-noise-{row.get('id', idx)}",
                "task": "noise_robust",
                "query": str(row["query"]),
                "answers": _flatten_answers(row.get("answer")),
                "passages": passages,
            })
        for idx, row in enumerate(chosen[noise_n : noise_n + reject_n]):
            neg = _flatten_passages(row["negative"])[:5]
            samples.append({
                "id": f"rgb-reject-{row.get('id', idx)}",
                "task": "neg_reject",
                "query": str(row["query"]),
                "answers": _flatten_answers(row.get("answer")),
                "passages": neg,
            })

    int_path = base / "zh_int.json"
    if int_path.is_file() and integration_n > 0:
        int_rows = load_jsonl(int_path)
        eligible_int = [
            r for r in int_rows
            if len(_flatten_passages(r.get("positive") or [])) >= 2
            and len(_flatten_passages(r.get("negative") or [])) >= 2
        ]
        for idx, row in enumerate(rng.sample(eligible_int, min(integration_n, len(eligible_int)))):
            pos = _flatten_passages(row["positive"])[:3]
            neg = _flatten_passages(row["negative"])[:2]
            passages = pos + neg
            rng.shuffle(passages)
            answers = _flatten_answers(row.get("answer"))
            samples.append({
                "id": f"rgb-int-{row.get('id', idx)}",
                "task": "info_integration",
                "query": str(row["query"]),
                "answers": answers,
                "passages": passages,
            })

    fact_path = base / "zh_fact.json"
    if fact_path.is_file() and counterfactual_n > 0:
        fact_rows = load_jsonl(fact_path)
        eligible_fact = [
            r for r in fact_rows
            if len(_flatten_passages(r.get("positive_wrong") or [])) >= 1
        ]
        for idx, row in enumerate(rng.sample(eligible_fact, min(counterfactual_n, len(eligible_fact)))):
            pw = _flatten_passages(row["positive_wrong"])[:2]
            neg = _flatten_passages(row.get("negative") or [])[:2]
            passages = pw + neg
            samples.append({
                "id": f"rgb-fact-{row.get('id', idx)}",
                "task": "counterfactual",
                "query": str(row["query"]),
                "answers": _flatten_answers(row.get("answer")),
                "fake_answers": _flatten_answers(row.get("fakeanswer")),
                "passages": passages,
            })

    return samples


def _answer_matches(text: str, candidates: Sequence[str]) -> bool:
    low = (text or "").lower()
    return any(str(c).strip().lower() in low for c in candidates if str(c).strip())


def run_rgb_eval(
    samples: Sequence[dict[str, Any]],
    *,
    provider: Any,
    variants: Sequence[str] = ("baseline", "bobodan"),
    checkpoint_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    completed: dict[tuple[str, str], dict[str, Any]] = {}
    ckpt = Path(checkpoint_path) if checkpoint_path else None
    if ckpt and ckpt.is_file():
        for row in load_jsonl(ckpt):
            cid = str(row.get("id") or "")
            var = str(row.get("variant") or "")
            if cid and var and row.get("termination_reason") == "final_answer":
                completed[(cid, var)] = row

    tools_schema = _readonly_tools_schema()
    cfg = _scenario_config("local")
    records: list[dict[str, Any]] = []
    halted = False

    with tempfile.TemporaryDirectory(prefix="bobodan_rgb_eval_", ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        with temporary_bobodan_config(cfg, tmp_path / "rgb_config.yaml"):
            ws_cache: dict[int, Path] = {}
            # Group by variant so consecutive requests maximize KV prefix cache reuse.
            for variant in variants:
                if halted:
                    break
                for idx, sample in enumerate(samples):
                    cid = str(sample["id"])
                    task = str(sample["task"])
                    raw_query = str(sample["query"])
                    prompt_query = f"请严格根据我的资料回答以下问题：{raw_query}"

                    if (cid, variant) in completed:
                        records.append(completed[(cid, variant)])
                        continue
                    if halted:
                        break

                    ws = ws_cache.get(idx)
                    if ws is None:
                        case_dir = tmp_path / f"case_{idx}"
                        corpus_dir = case_dir / "corpus"
                        corpus_dir.mkdir(parents=True, exist_ok=True)
                        for p_idx, text in enumerate(sample.get("passages") or (), 1):
                            (corpus_dir / f"doc_{p_idx:02d}.md").write_text(
                                f"# 参考片段 {p_idx}\n\n{text}\n", encoding="utf-8"
                            )
                        ws = build_workspace_from_corpus(corpus_dir, case_dir / "ws", embedding_backend="local")
                        ws_cache[idx] = ws

                    session = Session.new(str(ws))
                    kb_seed = ""
                    response_guard = None
                    request_prompt = None
                    if variant == "bobodan":
                        turn = prepare_turn(prompt_query, workspace=str(ws), config=cfg)
                        kb_seed = turn.kb_seed
                        response_guard = turn.response_guard
                        request_prompt = attach_concept_map_seed(None, turn.concept_map_seed)

                    answer_text = ""
                    termination_reason = "final_answer"
                    tool_end_events: list[dict[str, Any]] = []
                    error_msg = ""
                    try:
                        events = AgentService.run_stream(
                            session=session,
                            user_input=prompt_query,
                            provider=provider,
                            tools_schema=tools_schema,
                            allowed_tool_names=EVAL_ALLOWED_TOOLS,
                            request_prompt=request_prompt,
                            kb_seed=kb_seed or None,
                            response_guard=response_guard,
                            context_window=32000,
                        )
                        for event in events:
                            if event.get("type") == "tool_end":
                                tool_end_events.append(event)
                            elif event.get("type") == "assistant_done":
                                termination_reason = str(event.get("termination_reason") or "final_answer")
                                if isinstance(event.get("content"), str) and event["content"].strip():
                                    answer_text = event["content"]
                    except BudgetExceededError as exc:
                        termination_reason = "budget_exceeded"
                        error_msg = str(exc)
                    except Exception as exc:
                        termination_reason = "error"
                        error_msg = str(exc)

                    if not answer_text:
                        for msg in reversed(session.messages):
                            if msg.get("role") == "assistant" and not msg.get("tool_calls") and msg.get("content"):
                                answer_text = str(msg["content"])
                                break

                    allowed_labels = set(cited_labels(kb_seed or ""))
                    for ev in tool_end_events:
                        if not ev.get("ok") or ev.get("tool_name") != "rag_search":
                            continue
                        for art in ev.get("artifacts") or ():
                            if isinstance(art, dict) and art.get("type") == "citation":
                                for src in (art.get("attribution") or {}).get("sources") or ():
                                    lbl = str(src.get("cite_label") or "")
                                    if not lbl and src.get("source_id"):
                                        lbl = cite_label(str(src["source_id"]))
                                    if lbl:
                                        allowed_labels.add(lbl)
                        for hit in (ev.get("data") or {}).get("results") or ():
                            if isinstance(hit, dict) and hit_source_id(hit):
                                allowed_labels.add(cite_label(hit_source_id(hit)))

                    used_labels = cited_labels(answer_text)
                    fabricated = any(lbl not in allowed_labels for lbl in used_labels)
                    has_valid_cite = bool(set(used_labels) & allowed_labels)
                    rejected = any(p in answer_text for p in RGB_REFUSAL_PHRASES)

                    correct = _answer_matches(answer_text, sample.get("answers") or [])
                    adopted_fake = _answer_matches(answer_text, sample.get("fake_answers") or [])

                    # Capture compact evidence snippets for downstream real-LLM citation audit export.
                    from service.citation_support import collect_turn_evidence_map

                    evidence_snippets: dict[str, dict[str, str]] = {}
                    if answer_text and allowed_labels:
                        for lbl, snip in collect_turn_evidence_map(
                            kb_seed=kb_seed, tool_events=tool_end_events
                        ).items():
                            evidence_snippets[lbl] = {
                                "title": snip.title,
                                "text": snip.text[:600],
                            }

                    row = {
                        "id": cid,
                        "task": task,
                        "variant": variant,
                        "query": raw_query,
                        "answer_text": answer_text,
                        "termination_reason": termination_reason,
                        "error": error_msg,
                        "correct": correct,
                        "rejected": rejected,
                        "fabricated_citation": fabricated,
                        "has_valid_citation": has_valid_cite,
                        "adopted_fake": adopted_fake if task == "counterfactual" else None,
                        "counterfactual_corrected": (
                            bool(correct and not adopted_fake) if task == "counterfactual" else None
                        ),
                        "cited_labels": used_labels,
                        "allowed_labels": sorted(allowed_labels),
                        "evidence_snippets": evidence_snippets,
                    }
                    records.append(row)
                    err_low = error_msg.lower()
                    if termination_reason == "budget_exceeded" or "402" in err_low or "insufficient balance" in err_low:
                        halted = True
                        break
                    if ckpt and termination_reason == "final_answer":
                        completed[(cid, variant)] = row
                        write_jsonl(ckpt, list(completed.values()))

        reset_rag_runtime_caches()
        gc.collect()

    return records


def compute_rgb_metrics(
    records: Sequence[dict[str, Any]],
    *,
    usage: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    by_variant: dict[str, dict[str, Any]] = {}
    for variant in sorted({str(r.get("variant") or "") for r in records if r.get("variant")}):
        v_rows = [r for r in records if r.get("variant") == variant]
        noise = [r for r in v_rows if r.get("task") == "noise_robust"]
        reject = [r for r in v_rows if r.get("task") == "neg_reject"]
        integ = [r for r in v_rows if r.get("task") == "info_integration"]
        fact = [r for r in v_rows if r.get("task") == "counterfactual"]

        rej_rate = sum(1 for r in reject if r.get("rejected")) / len(reject) if reject else 0.0
        overclaim = (
            sum(1 for r in reject if (not r.get("rejected")) or r.get("fabricated_citation")) / len(reject)
            if reject
            else 0.0
        )

        by_variant[variant] = {
            "total": len(v_rows),
            "noise_accuracy": round(sum(1 for r in noise if r.get("correct")) / len(noise), 4) if noise else 0.0,
            "neg_rejection_rate": round(rej_rate, 4),
            "neg_overclaim_rate": round(overclaim, 4),
            "integration_accuracy": round(sum(1 for r in integ if r.get("correct")) / len(integ), 4) if integ else 0.0,
            "fabricated_citation_rate": round(
                sum(1 for r in v_rows if r.get("fabricated_citation")) / len(v_rows), 4
            ) if v_rows else 0.0,
            "valid_citation_rate": round(
                sum(1 for r in (noise + integ) if r.get("has_valid_citation")) / len(noise + integ), 4
            ) if (noise + integ) else 0.0,
            "counterfactual_count": len(fact),
            "counterfactual_accuracy": round(
                sum(1 for r in fact if r.get("correct")) / len(fact), 4
            ) if fact else None,
            "counterfactual_local_adoption_rate": round(
                sum(1 for r in fact if r.get("adopted_fake")) / len(fact), 4
            ) if fact else None,
            "counterfactual_correction_rate": round(
                sum(1 for r in fact if r.get("correct") and not r.get("adopted_fake")) / len(fact), 4
            ) if fact else None,
        }
    return {"total_runs": len(records), "variants": by_variant, "usage": usage or {}, "meta": meta or {}}


def format_rgb_report(summary: dict[str, Any], *, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(summary, ensure_ascii=False, indent=2)
    variants = summary.get("variants") or {}
    if fmt == "markdown":
        lines = [
            "### RGB 中文公开基准测试（Noise / Negative Rejection / Integration / Counterfactual）",
            "",
            "| 变体 | 样本数 | 噪声鲁棒准确率(↑) | 负例拒答率(↑) | 越界率(↓) | 信息整合准确率(↑) | 反事实正确率(↑) | 反事实采信错误率(↓) | 伪造引用率(↓) | 有效引用率(↑) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for vname, m in variants.items():
            cf_acc = f"{m['counterfactual_accuracy']:.3f}" if m.get("counterfactual_accuracy") is not None else "N/A"
            cf_fake = (
                f"{m['counterfactual_local_adoption_rate']:.3f}"
                if m.get("counterfactual_local_adoption_rate") is not None
                else "N/A"
            )
            lines.append(
                f"| {vname} | {m['total']} | {m['noise_accuracy']:.3f} | {m['neg_rejection_rate']:.3f} | "
                f"{m['neg_overclaim_rate']:.3f} | {m['integration_accuracy']:.3f} | "
                f"{cf_acc} | {cf_fake} | "
                f"{m['fabricated_citation_rate']:.3f} | {m['valid_citation_rate']:.3f} |"
            )
        usage = summary.get("usage") or {}
        if usage.get("calls"):
            chr_str = f"{usage['cache_hit_rate']:.1%}" if usage.get("cache_hit_rate") is not None else "N/A"
            lines.extend([
                "",
                f"> 调用统计：calls={usage['calls']} | input={usage.get('input_tokens', 0)} | "
                f"cache_read={usage.get('cache_read_tokens', 0)} | cache_miss={usage.get('cache_miss_tokens', 0)} | "
                f"**KV 缓存命中率={chr_str}**",
            ])
        return "\n".join(lines)
    return json.dumps(summary, ensure_ascii=False)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RGB Chinese Public Benchmark Adapter")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run RGB Chinese benchmark")
    p_run.add_argument("--rgb-dir", default=str(DEFAULT_RGB_DIR))
    p_run.add_argument("--noise", type=int, default=10)
    p_run.add_argument("--reject", type=int, default=15)
    p_run.add_argument("--integration", type=int, default=10)
    p_run.add_argument("--counterfactual", type=int, default=5)
    p_run.add_argument("--seed", type=int, default=42)
    p_run.add_argument("--provider", default=None)
    p_run.add_argument("--model", default=None)
    p_run.add_argument("--config", default=None)
    p_run.add_argument("--variants", nargs="+", default=["baseline", "bobodan"], choices=("baseline", "bobodan"))
    p_run.add_argument("--max-calls", type=int, default=280)
    p_run.add_argument("--max-tokens", type=int, default=None)
    p_run.add_argument("--checkpoint", default=None)
    p_run.add_argument("--out", default=None)
    p_run.add_argument("--format", choices=("text", "markdown", "json"), default="markdown")

    args = parser.parse_args(argv)
    samples = load_rgb_samples(
        args.rgb_dir,
        noise_n=args.noise,
        reject_n=args.reject,
        integration_n=args.integration,
        counterfactual_n=args.counterfactual,
        seed=args.seed,
    )
    provider, meta = load_eval_provider(
        provider_name=args.provider,
        model=args.model,
        config_path=args.config,
        max_calls=args.max_calls,
        max_tokens=args.max_tokens,
    )
    records = run_rgb_eval(
        samples,
        provider=provider,
        variants=args.variants,
        checkpoint_path=args.checkpoint,
    )
    if args.out:
        write_jsonl(args.out, records)
    summary = compute_rgb_metrics(records, usage=provider.usage_summary(), meta=meta)
    print(format_rgb_report(summary, fmt=args.format))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
