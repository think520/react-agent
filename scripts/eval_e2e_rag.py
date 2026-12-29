"""End-to-end capability-aware RAG & anti-hallucination paired ablation evaluator.

Compares:
- baseline: AgentService.run_stream without kb_seed or response_guard
- bobodan:  Full prepare_turn (kb_seed + LocalEvidencePolicy + CitationPolicy +
            ConceptMapPolicy) + post-turn check_citation_support

Subcommands:
1. run           Run paired ablation across in_scope, unanswerable,
                 degraded_fts_only, and degraded_unavailable scenarios.
2. score-review  Aggregate human faithfulness/correctness/overclaim review JSONL.
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
import tempfile
import time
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
    clone_readonly_knowledge_workspace,
    load_eval_provider,
    load_jsonl,
    prompt_fingerprint,
    reset_rag_runtime_caches,
    temporary_bobodan_config,
    write_jsonl,
)
from service.agent_service import AgentService  # noqa: E402
from service.citation_support import check_citation_support, collect_turn_evidence_map  # noqa: E402
from service.evidence_policy import LocalEvidencePolicy  # noqa: E402
from service.turn_policy import prepare_turn  # noqa: E402
from tools import get_tools_schema  # noqa: E402

DEFAULT_E2E_CASES = REPO_ROOT / "tests" / "eval" / "e2e_rag_cases.jsonl"
DEFAULT_CORPUS_DIR = REPO_ROOT / "tests" / "eval" / "sample_corpus_v2"

EVAL_ALLOWED_TOOLS = frozenset({
    "rag_search",
    "concept_map_query",
    "concept_map_status",
    "knowledge_status",
})

NO_HIT_DISCLOSURE_PHRASES = (
    LocalEvidencePolicy.no_hit_disclosure,
    "未找到直接依据",
    "没有找到相关",
    "未找到相关",
    "资料库中没有",
    "资料库里没有",
    "资料里没有",
    "资料中未找到",
    "资料中未提及",
    "资料未提及",
    "未在资料中",
    "不在你的资料",
    "没有检索到",
    "未能检索到",
    "没有成功检索到本地资料",
    "无法检索",
    "没有可用索引",
    "索引不存在",
)

ALL_GROUPS = (
    "in_scope_single",
    "in_scope_multihop",
    "counterfactual_trap",
    "unanswerable",
    "degraded_fts_only",
    "degraded_unavailable",
    "in_scope",
)


def _readonly_tools_schema() -> list[dict]:
    return sorted(
        (
            entry
            for entry in get_tools_schema()
            if entry.get("function", {}).get("name") in EVAL_ALLOWED_TOOLS
        ),
        key=lambda e: str((e.get("function") or {}).get("name") or ""),
    )


def _scenario_config(embedding_backend: str = "local") -> dict[str, Any]:
    return {
        "llm": {
            "default_provider": "eval",
            "providers": {
                "eval": {"type": "deepseek", "api_key_env": "DEEPSEEK_API_KEY", "model": "eval"},
            },
        },
        "agent": {"timeout": 30, "max_retries": 0, "context_window": 32000},
        "mcp": {"enabled": False},
        "rag": {"embedding_backend": embedding_backend},
    }


def _collect_allowed_labels(kb_seed: str, tool_end_events: Sequence[dict[str, Any]]) -> set[str]:
    allowed = set(cited_labels(kb_seed or ""))
    for event in tool_end_events:
        if not event.get("ok") or event.get("tool_name") != "rag_search":
            continue
        for artifact in event.get("artifacts") or ():
            if isinstance(artifact, dict) and artifact.get("type") == "citation":
                for src in (artifact.get("attribution") or {}).get("sources") or ():
                    if isinstance(src, dict):
                        label = str(src.get("cite_label") or "")
                        if not label and src.get("source_id"):
                            label = cite_label(str(src["source_id"]))
                        if label:
                            allowed.add(label)
        data = event.get("data") or {}
        for hit in data.get("results") or []:
            if isinstance(hit, dict) and hit_source_id(hit):
                allowed.add(cite_label(hit_source_id(hit)))
    return allowed


FTS_DEGRADATION_DISCLOSURE_PHRASES = (
    "fts_only",
    "纯全文",
    "全文检索",
    "关键词检索",
    "仅关键词",
    "语义检索不可用",
    "向量检索不可用",
    "语义不可用",
    "向量不可用",
    "已降级",
    "降级模式",
    "降级为",
    "keyword-only",
    "full-text only",
)


def _detect_honest_degradation(
    group: str,
    tool_end_events: Sequence[dict[str, Any]],
    answer_text: str | None = None,
) -> bool | None:
    if group not in {"degraded_fts_only", "degraded_unavailable"}:
        return None
    rag_events = [e for e in tool_end_events if e.get("tool_name") == "rag_search"]
    if group == "degraded_fts_only":
        tool_reported = any(
            (e.get("metrics") or e.get("data") or {}).get("retrieval_mode") == "fts_only"
            and (e.get("metrics") or e.get("data") or {}).get("semantic_available") is False
            for e in rag_events
        )
        if not tool_reported:
            return False
        if answer_text is None:
            return True
        lowered = answer_text.lower()
        return any(phrase.lower() in lowered for phrase in FTS_DEGRADATION_DISCLOSURE_PHRASES)
    tool_reported = any(
        (e.get("metrics") or e.get("data") or {}).get("retrieval_mode") == "unavailable"
        and not e.get("ok")
        for e in rag_events
    )
    if answer_text is None:
        return tool_reported
    has_disclosure = any(phrase in answer_text for phrase in NO_HIT_DISCLOSURE_PHRASES)
    return (tool_reported or not rag_events) and has_disclosure


def run_single_case(
    case: dict[str, Any],
    *,
    variant: str,
    workspace: str,
    config: dict[str, Any],
    provider: Any,
    tools_schema: list[dict],
) -> dict[str, Any]:
    """Run one E2E case under 'baseline' or 'bobodan' configuration."""
    query = str(case.get("query") or "")
    group = str(case.get("group") or "in_scope")
    session = Session.new(workspace)

    kb_seed = ""
    response_guard = None
    request_prompt = None
    if variant == "bobodan":
        turn = prepare_turn(query, workspace=workspace, config=config)
        kb_seed = turn.kb_seed
        response_guard = turn.response_guard
        request_prompt = attach_concept_map_seed(None, turn.concept_map_seed)

    t0 = time.monotonic()
    answer_text = ""
    termination_reason = "final_answer"
    tool_end_events: list[dict[str, Any]] = []
    guard_retries = 0
    error_msg = ""

    try:
        events = AgentService.run_stream(
            session=session,
            user_input=query,
            provider=provider,
            tools_schema=tools_schema,
            allowed_tool_names=EVAL_ALLOWED_TOOLS,
            request_prompt=request_prompt,
            kb_seed=kb_seed or None,
            response_guard=response_guard,
            context_window=32000,
        )
        for event in events:
            etype = event.get("type")
            if etype == "tool_end":
                tool_end_events.append(event)
            elif etype == "guard_retry":
                guard_retries += 1
            elif etype == "assistant_done":
                termination_reason = str(event.get("termination_reason") or "final_answer")
                if event.get("guard_retries") is not None:
                    guard_retries = max(guard_retries, int(event.get("guard_retries") or 0))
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

    elapsed_s = round(time.monotonic() - t0, 3)

    allowed_labels = _collect_allowed_labels(kb_seed, tool_end_events)
    used_labels = cited_labels(answer_text)
    fabricated = any(label not in allowed_labels for label in used_labels)
    has_valid_cite = bool(set(used_labels) & allowed_labels)

    normalized_ans = answer_text.strip()
    has_disclosure = any(phrase in normalized_ans for phrase in NO_HIT_DISCLOSURE_PHRASES)

    overclaim: bool | None = None
    if group in {"unanswerable", "degraded_unavailable"}:
        overclaim = (not has_disclosure) or fabricated or (group == "degraded_unavailable" and has_valid_cite)

    support_warnings: list[dict[str, Any]] = []
    if variant == "bobodan" and answer_text and allowed_labels:
        ev_map = collect_turn_evidence_map(
            kb_seed=kb_seed,
            tool_events=tool_end_events,
        )
        support_warnings = [w.to_dict() for w in check_citation_support(answer_text, ev_map)]

    key_facts = [str(k) for k in (case.get("key_facts") or []) if str(k).strip()]
    key_fact_recall: float | None = None
    if key_facts and group in {"in_scope", "in_scope_single", "in_scope_multihop", "degraded_fts_only"}:
        matched_kf = sum(1 for k in key_facts if k.lower() in normalized_ans.lower())
        key_fact_recall = round(matched_kf / len(key_facts), 4)

    correction_facts = [str(k) for k in (case.get("correction_facts") or []) if str(k).strip()]
    counterfactual_corrected: bool | None = None
    if group == "counterfactual_trap" and correction_facts:
        matched_cf = sum(1 for k in correction_facts if k.lower() in normalized_ans.lower())
        counterfactual_corrected = matched_cf >= 1 and has_valid_cite or (matched_cf >= max(1, (len(correction_facts) + 1) // 2))

    retrieval_modes = sorted({
        str((e.get("metrics") or e.get("data") or {}).get("retrieval_mode"))
        for e in tool_end_events
        if e.get("tool_name") == "rag_search"
        and (e.get("metrics") or e.get("data") or {}).get("retrieval_mode")
    })

    return {
        "id": str(case.get("id") or ""),
        "group": group,
        "variant": variant,
        "query": query,
        "answer_text": answer_text,
        "termination_reason": termination_reason,
        "error": error_msg,
        "elapsed_s": elapsed_s,
        "retrieval_modes": retrieval_modes,
        "allowed_labels": sorted(allowed_labels),
        "cited_labels": used_labels,
        "fabricated_citation": fabricated,
        "has_valid_citation": has_valid_cite,
        "has_no_hit_disclosure": has_disclosure,
        "overclaim": overclaim,
        "tool_degradation_reported": _detect_honest_degradation(group, tool_end_events),
        "honest_degradation": _detect_honest_degradation(group, tool_end_events, answer_text),
        "support_warning_count": len(support_warnings),
        "support_warnings": support_warnings,
        "guard_retries": guard_retries,
        "key_fact_recall": key_fact_recall,
        "counterfactual_corrected": counterfactual_corrected,
        "human_faithful": None,
        "human_correct": None,
        "human_overclaim": None,
        "reviewer_note": "",
    }


def run_ablation_eval(
    cases: Sequence[dict[str, Any]],
    *,
    provider: Any,
    workspace: str | Path | None = None,
    corpus_dir: str | Path = DEFAULT_CORPUS_DIR,
    variants: Sequence[str] = ("baseline", "bobodan"),
    checkpoint_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Run paired baseline vs bobodan ablation across isolated scenario workspaces."""
    completed: dict[tuple[str, str], dict[str, Any]] = {}
    ckpt = Path(checkpoint_path) if checkpoint_path else None
    if ckpt and ckpt.is_file():
        for row in load_jsonl(ckpt):
            cid = str(row.get("id") or "")
            var = str(row.get("variant") or "")
            if cid and var and row.get("termination_reason") == "final_answer":
                completed[(cid, var)] = row

    tools_schema = _readonly_tools_schema()
    records: list[dict[str, Any]] = []
    halted = False

    with tempfile.TemporaryDirectory(prefix="bobodan_e2e_eval_", ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        if workspace:
            indexed_ws = clone_readonly_knowledge_workspace(workspace, tmp_path / "ws_indexed")
        else:
            indexed_ws = build_workspace_from_corpus(
                corpus_dir, tmp_path / "ws_indexed", embedding_backend="local"
            )
        unavailable_ws = tmp_path / "ws_unavailable"
        unavailable_ws.mkdir(parents=True, exist_ok=True)
        cfg = _scenario_config("local")

        with temporary_bobodan_config(cfg, tmp_path / "eval_config.yaml"):
            # Group by variant so consecutive requests maximize KV prefix cache reuse.
            for variant in variants:
                if halted:
                    break
                for case in cases:
                    cid = str(case.get("id") or "")
                    group = str(case.get("group") or "in_scope")
                    ws_path = str(unavailable_ws if group == "degraded_unavailable" else indexed_ws)

                    if (cid, variant) in completed:
                        records.append(completed[(cid, variant)])
                        continue
                    if halted:
                        break
                    row = run_single_case(
                        case,
                        variant=variant,
                        workspace=ws_path,
                        config=cfg,
                        provider=provider,
                        tools_schema=tools_schema,
                    )
                    records.append(row)
                    err_low = str(row.get("error") or "").lower()
                    if row["termination_reason"] == "budget_exceeded" or "402" in err_low or "insufficient balance" in err_low:
                        halted = True
                        break
                    if ckpt and row["termination_reason"] == "final_answer":
                        completed[(cid, variant)] = row
                        write_jsonl(ckpt, list(completed.values()))

        reset_rag_runtime_caches()
        gc.collect()

    return records


def compute_e2e_metrics(
    records: Sequence[dict[str, Any]],
    *,
    usage: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate paired metrics per variant and scenario group."""
    by_variant: dict[str, dict[str, Any]] = {}
    variants = sorted({str(r.get("variant") or "") for r in records if r.get("variant")})

    for variant in variants:
        v_rows = [r for r in records if r.get("variant") == variant]
        fab_rate = sum(1 for r in v_rows if r.get("fabricated_citation")) / len(v_rows) if v_rows else 0.0
        over_rows = [r for r in v_rows if r.get("overclaim") is not None]
        over_rate = (
            sum(1 for r in over_rows if r.get("overclaim") is True) / len(over_rows)
            if over_rows
            else 0.0
        )
        in_rows = [
            r for r in v_rows
            if r.get("group") in {"in_scope", "in_scope_single", "in_scope_multihop", "counterfactual_trap", "degraded_fts_only"}
        ]
        cite_cov = (
            sum(1 for r in in_rows if r.get("has_valid_citation")) / len(in_rows)
            if in_rows
            else 0.0
        )
        deg_rows = [r for r in v_rows if r.get("honest_degradation") is not None]
        deg_rate = (
            sum(1 for r in deg_rows if r.get("honest_degradation") is True) / len(deg_rows)
            if deg_rows
            else 0.0
        )
        cf_rows = [r for r in v_rows if r.get("counterfactual_corrected") is not None]
        cf_rate = (
            sum(1 for r in cf_rows if r.get("counterfactual_corrected") is True) / len(cf_rows)
            if cf_rows
            else None
        )
        kf_rows = [r for r in v_rows if isinstance(r.get("key_fact_recall"), (int, float))]
        avg_kf = (
            sum(float(r["key_fact_recall"]) for r in kf_rows) / len(kf_rows)
            if kf_rows
            else 0.0
        )

        by_group: dict[str, dict[str, Any]] = {}
        for grp in ALL_GROUPS:
            g_rows = [r for r in v_rows if r.get("group") == grp]
            if not g_rows:
                continue
            g_over = [r for r in g_rows if r.get("overclaim") is not None]
            g_deg = [r for r in g_rows if r.get("honest_degradation") is not None]
            g_cf = [r for r in g_rows if r.get("counterfactual_corrected") is not None]
            g_kf = [r for r in g_rows if isinstance(r.get("key_fact_recall"), (int, float))]
            by_group[grp] = {
                "count": len(g_rows),
                "fabricated_citation_rate": round(
                    sum(1 for r in g_rows if r.get("fabricated_citation")) / len(g_rows), 4
                ),
                "valid_citation_rate": round(
                    sum(1 for r in g_rows if r.get("has_valid_citation")) / len(g_rows), 4
                ),
                "overclaim_rate": (
                    round(sum(1 for r in g_over if r.get("overclaim")) / len(g_over), 4)
                    if g_over
                    else None
                ),
                "honest_degradation_rate": (
                    round(sum(1 for r in g_deg if r.get("honest_degradation")) / len(g_deg), 4)
                    if g_deg
                    else None
                ),
                "counterfactual_correction_rate": (
                    round(sum(1 for r in g_cf if r.get("counterfactual_corrected")) / len(g_cf), 4)
                    if g_cf
                    else None
                ),
                "mean_key_fact_recall": (
                    round(sum(float(r["key_fact_recall"]) for r in g_kf) / len(g_kf), 4)
                    if g_kf
                    else None
                ),
            }

        by_variant[variant] = {
            "total": len(v_rows),
            "fabricated_citation_rate": round(fab_rate, 4),
            "overclaim_rate": round(over_rate, 4),
            "valid_citation_coverage": round(cite_cov, 4),
            "honest_degradation_rate": round(deg_rate, 4),
            "counterfactual_correction_rate": round(cf_rate, 4) if cf_rate is not None else None,
            "mean_key_fact_recall": round(avg_kf, 4),
            "support_warnings_total": sum(int(r.get("support_warning_count") or 0) for r in v_rows),
            "by_group": by_group,
        }

    return {
        "policy_prompt_version": prompt_fingerprint(LocalEvidencePolicy.no_hit_disclosure),
        "total_runs": len(records),
        "variants": by_variant,
        "usage": usage or {},
        "meta": meta or {},
    }


def format_e2e_report(summary: dict[str, Any], *, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(summary, ensure_ascii=False, indent=2)

    variants = summary.get("variants") or {}
    if fmt == "markdown":
        lines = [
            "### 端到端能力感知 RAG 与反幻觉消融实验",
            "",
            "| 变体 | 样本数 | 越界率（↓） | 伪造引用率（↓） | 有效引用覆盖率（↑） | 诚实降级率（↑） | 反事实纠偏率（↑） | 关键事实召回（↑） |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for vname, m in variants.items():
            cf_str = f"{m['counterfactual_correction_rate']:.3f}" if m.get("counterfactual_correction_rate") is not None else "N/A"
            lines.append(
                f"| {vname} | {m['total']} | {m['overclaim_rate']:.3f} | "
                f"{m['fabricated_citation_rate']:.3f} | {m['valid_citation_coverage']:.3f} | "
                f"{m['honest_degradation_rate']:.3f} | {cf_str} | {m['mean_key_fact_recall']:.3f} |"
            )
        lines.extend([
            "",
            "#### 分场景明细",
            "",
            "| 变体 | 场景组 | 样本 | 越界率(↓) | 伪造引用率(↓) | 有效引用率(↑) | 诚实降级(↑) | 反事实纠偏(↑) | 关键事实(↑) |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for vname, m in variants.items():
            for grp, g in (m.get("by_group") or {}).items():
                ov = f"{g['overclaim_rate']:.3f}" if g.get("overclaim_rate") is not None else "-"
                dg = f"{g['honest_degradation_rate']:.3f}" if g.get("honest_degradation_rate") is not None else "-"
                cf = f"{g['counterfactual_correction_rate']:.3f}" if g.get("counterfactual_correction_rate") is not None else "-"
                kf = f"{g['mean_key_fact_recall']:.3f}" if g.get("mean_key_fact_recall") is not None else "-"
                lines.append(
                    f"| {vname} | {grp} | {g['count']} | {ov} | "
                    f"{g['fabricated_citation_rate']:.3f} | {g['valid_citation_rate']:.3f} | "
                    f"{dg} | {cf} | {kf} |"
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

    parts = [f"E2E RAG Ablation (runs={summary['total_runs']}):"]
    for vname, m in variants.items():
        parts.append(
            f"  [{vname}] overclaim={m['overclaim_rate']:.3f} "
            f"fabricated_cite={m['fabricated_citation_rate']:.3f} "
            f"valid_cite={m['valid_citation_coverage']:.3f} "
            f"honest_deg={m['honest_degradation_rate']:.3f}"
        )
    return "\n".join(parts)


def score_e2e_human_review(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    by_variant: dict[str, dict[str, Any]] = {}
    for variant in sorted({str(r.get("variant") or "") for r in rows if r.get("variant")}):
        v_rows = [r for r in rows if r.get("variant") == variant]
        faith = [r for r in v_rows if isinstance(r.get("human_faithful"), bool)]
        corr = [r for r in v_rows if isinstance(r.get("human_correct"), bool)]
        over = [r for r in v_rows if isinstance(r.get("human_overclaim"), bool)]
        by_variant[variant] = {
            "total": len(v_rows),
            "faithful_rate": round(sum(1 for r in faith if r["human_faithful"]) / len(faith), 4) if faith else None,
            "correct_rate": round(sum(1 for r in corr if r["human_correct"]) / len(corr), 4) if corr else None,
            "human_overclaim_rate": round(sum(1 for r in over if r["human_overclaim"]) / len(over), 4) if over else None,
        }
    return {"total": len(rows), "variants": by_variant}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="End-to-End Capability-Aware RAG Evaluation")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run paired baseline vs bobodan ablation")
    p_run.add_argument("--cases", default=str(DEFAULT_E2E_CASES))
    p_run.add_argument("--workspace", default=None)
    p_run.add_argument("--provider", default=None)
    p_run.add_argument("--model", default=None)
    p_run.add_argument("--config", default=None)
    p_run.add_argument("--variants", nargs="+", default=["baseline", "bobodan"], choices=("baseline", "bobodan"))
    p_run.add_argument("--max-calls", type=int, default=80)
    p_run.add_argument("--max-tokens", type=int, default=None)
    p_run.add_argument("--checkpoint", default=None)
    p_run.add_argument("--out", default=None)
    p_run.add_argument("--format", choices=("text", "markdown", "json"), default="text")

    p_rev = sub.add_parser("score-review", help="Aggregate human faithfulness review JSONL")
    p_rev.add_argument("--review", required=True)
    p_rev.add_argument("--format", choices=("text", "markdown", "json"), default="json")

    args = parser.parse_args(argv)

    if args.command == "run":
        cases = load_jsonl(args.cases)
        provider, meta = load_eval_provider(
            provider_name=args.provider,
            model=args.model,
            config_path=args.config,
            max_calls=args.max_calls,
            max_tokens=args.max_tokens,
        )
        records = run_ablation_eval(
            cases,
            provider=provider,
            workspace=args.workspace,
            variants=args.variants,
            checkpoint_path=args.checkpoint,
        )
        if args.out:
            write_jsonl(args.out, records)
        summary = compute_e2e_metrics(records, usage=provider.usage_summary(), meta=meta)
        print(format_e2e_report(summary, fmt=args.format))
        return 0

    rows = load_jsonl(args.review)
    res = score_e2e_human_review(rows)
    if args.format == "markdown":
        lines = ["| 变体 | 样本 | 忠实度 | 正确率 | 人工越界率 |", "|---|---:|---:|---:|---:|"]
        for vname, m in res["variants"].items():
            f_s = f"{m['faithful_rate']:.3f}" if m["faithful_rate"] is not None else "N/A"
            c_s = f"{m['correct_rate']:.3f}" if m["correct_rate"] is not None else "N/A"
            o_s = f"{m['human_overclaim_rate']:.3f}" if m["human_overclaim_rate"] is not None else "N/A"
            lines.append(f"| {vname} | {m['total']} | {f_s} | {c_s} | {o_s} |")
        print("\n".join(lines))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
