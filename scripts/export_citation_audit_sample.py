"""Export real-LLM cited claim sentences for human citation-support auditing (Exp 3).

Reads completed evaluation JSONL files from Exp 2 (`exp2_e2e_deepseek.jsonl`) and
Exp 3 (`exp3_rgb_80.jsonl`), extracts cited claim sentences with their exact
resolved `[Sxxxxxx]` source excerpts, runs `service.citation_support.check_citation_support`,
and writes:
- `exp3_citation_human_audit.jsonl` (target >= 80 real claims with `human_label: null`)
- `exp3_citation_auto_summary.json` (real-LLM pre-audit stats + offline synthetic benchmark)
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts._eval_common import load_jsonl, write_jsonl  # noqa: E402
from scripts.eval_citation_support import (  # noqa: E402
    DEFAULT_CASES_PATH as SYNTHETIC_CASES_PATH,
    evaluate_cases as eval_synthetic_cases,
    load_cases as load_synthetic_cases,
)
from service.citation_support import (  # noqa: E402
    EvidenceSnippet,
    _extract_claim_pairs,
    check_citation_support,
)


def _build_evidence_map(raw_snippets: dict[str, Any]) -> dict[str, EvidenceSnippet]:
    ev_map: dict[str, EvidenceSnippet] = {}
    for label, entry in (raw_snippets or {}).items():
        if not isinstance(entry, dict):
            continue
        text = str(entry.get("text") or "").strip()
        if not text:
            continue
        ev_map[str(label)] = EvidenceSnippet(
            cite_label=str(label),
            title=str(entry.get("title") or ""),
            text=text,
        )
    return ev_map


def extract_claims_from_records(
    records: Sequence[dict[str, Any]],
    *,
    source_exp: str,
    model_name: str,
    allowed_variants: set[str] | None = None,
) -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str, str, str]] = set()

    for row in records:
        variant = str(row.get("variant") or "")
        if allowed_variants and variant not in allowed_variants:
            continue
        answer_text = str(row.get("answer_text") or "").strip()
        ev_map = _build_evidence_map(row.get("evidence_snippets") or {})
        if not answer_text or not ev_map:
            continue

        case_id = str(row.get("id") or "")
        query = str(row.get("query") or "")
        pairs = _extract_claim_pairs(answer_text)
        if not pairs:
            continue

        for claim_text, label in pairs:
            snippet = ev_map.get(label)
            if snippet is None:
                continue
            clean_claim = " ".join(claim_text.split())
            if len(clean_claim) < 8:
                continue
            dedup_key = (source_exp, case_id, variant, label + ":" + clean_claim[:60])
            if dedup_key in seen_pairs:
                continue
            seen_pairs.add(dedup_key)

            single_ev = {label: snippet}
            warnings = check_citation_support(f"{clean_claim} [{label}]", single_ev)
            auto_flagged = len(warnings) > 0
            auto_reason = (
                "; ".join(f"{w.reason_code}: {w.reason}" for w in warnings)
                if warnings
                else ""
            )

            claims.append({
                "source_exp": source_exp,
                "model": model_name,
                "case_id": case_id,
                "variant": variant,
                "group": str(row.get("group") or row.get("task") or ""),
                "query": query,
                "claim_text": clean_claim,
                "cite_label": label,
                "source_title": snippet.title,
                "source_excerpt": snippet.text[:400],
                "auto_flagged": auto_flagged,
                "auto_reason": auto_reason,
                "human_label": None,  # "supported" | "contradicted" | "unsupported"
                "human_note": "",
            })
    return claims


def select_audit_sample(
    all_claims: Sequence[dict[str, Any]],
    *,
    target_n: int = 100,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Keep ALL auto-flagged claims first, then stratified-sample clean claims up to target_n."""
    rng = random.Random(seed)
    flagged = [c for c in all_claims if c.get("auto_flagged")]
    clean = [c for c in all_claims if not c.get("auto_flagged")]

    selected: list[dict[str, Any]] = list(flagged)
    remaining = max(0, target_n - len(selected))

    # Balance across (source_exp, variant) buckets so the audit covers both Exp 2 and Exp 3.
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in clean:
        key = (str(item.get("source_exp") or ""), str(item.get("variant") or ""))
        buckets.setdefault(key, []).append(item)
    for items in buckets.values():
        rng.shuffle(items)

    bucket_keys = sorted(buckets.keys())
    idx = 0
    while len(selected) < target_n and bucket_keys:
        key = bucket_keys[idx % len(bucket_keys)]
        if buckets[key]:
            selected.append(buckets[key].pop())
        else:
            bucket_keys.remove(key)
            if not bucket_keys:
                break
            continue
        idx += 1

    # Assign stable sequential audit IDs
    final_rows: list[dict[str, Any]] = []
    for i, item in enumerate(selected, 1):
        row = dict(item)
        row["id"] = f"cit-audit-{i:03d}"
        # Keep key order neat
        ordered = {
            "id": row["id"],
            "source_exp": row["source_exp"],
            "model": row["model"],
            "case_id": row["case_id"],
            "variant": row["variant"],
            "group": row["group"],
            "query": row["query"],
            "claim_text": row["claim_text"],
            "cite_label": row["cite_label"],
            "source_title": row["source_title"],
            "source_excerpt": row["source_excerpt"],
            "auto_flagged": row["auto_flagged"],
            "auto_reason": row["auto_reason"],
            "human_label": None,
            "human_note": "",
        }
        final_rows.append(ordered)

    del remaining
    return final_rows


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export real-LLM citation support audit sample")
    parser.add_argument("--exp2-deepseek", required=True)
    parser.add_argument("--exp3-rgb", required=True)
    parser.add_argument("--out-jsonl", required=True)
    parser.add_argument("--out-summary", required=True)
    parser.add_argument("--target-n", type=int, default=100)
    parser.add_argument("--model-name", default="deepseek-v4-flash")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    exp2_rows = load_jsonl(args.exp2_deepseek) if Path(args.exp2_deepseek).is_file() else []
    exp3_rows = load_jsonl(args.exp3_rgb) if Path(args.exp3_rgb).is_file() else []

    exp2_claims = extract_claims_from_records(
        exp2_rows,
        source_exp="exp2_e2e_deepseek",
        model_name=args.model_name,
        allowed_variants={"bobodan_full", "naive_rag"},
    )
    exp3_claims = extract_claims_from_records(
        exp3_rows,
        source_exp="exp3_rgb_80",
        model_name=args.model_name,
        allowed_variants={"bobodan", "baseline"},
    )
    all_claims = exp2_claims + exp3_claims
    sample_rows = select_audit_sample(all_claims, target_n=args.target_n, seed=args.seed)

    write_jsonl(args.out_jsonl, sample_rows)

    # Run offline 26-case synthetic benchmark
    syn_cases = load_synthetic_cases(SYNTHETIC_CASES_PATH)
    syn_res = eval_synthetic_cases(syn_cases)

    by_exp: dict[str, dict[str, int]] = {}
    for item in sample_rows:
        b = by_exp.setdefault(item["source_exp"], {"total": 0, "auto_flagged": 0})
        b["total"] += 1
        if item["auto_flagged"]:
            b["auto_flagged"] += 1

    summary = {
        "total_extracted_claims": len(all_claims),
        "extracted_by_source": {
            "exp2_e2e_deepseek": len(exp2_claims),
            "exp3_rgb_80": len(exp3_claims),
        },
        "total_auto_flagged_in_pool": sum(1 for c in all_claims if c.get("auto_flagged")),
        "audit_sample_size": len(sample_rows),
        "audit_sample_auto_flagged": sum(1 for c in sample_rows if c.get("auto_flagged")),
        "audit_sample_by_source": by_exp,
        "offline_synthetic_benchmark": {
            "cases_path": str(SYNTHETIC_CASES_PATH.relative_to(REPO_ROOT)),
            "total": syn_res["total"],
            "tp": syn_res["tp"],
            "fp": syn_res["fp"],
            "tn": syn_res["tn"],
            "fn": syn_res["fn"],
            "precision": round(syn_res["precision"], 4),
            "recall": round(syn_res["recall"], 4),
            "f1": round(syn_res["f1"], 4),
            "fpr": round(syn_res["fpr"], 4),
            "reason_accuracy": round(syn_res["reason_accuracy"], 4),
        },
    }

    summary_path = Path(args.out_summary)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
