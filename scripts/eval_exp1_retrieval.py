"""Exp 1: Chinese Multi-Format Retrieval Benchmark (FTS5 vs Vector vs Hybrid RRF + Weight Ablation).

Runs read-only evaluation on:
1. Real `note/vault` workspace (64 cases: 52 paraphrase + 12 keyword covering md/pdf/docx/txt)
   using production KBSQLiteStore, QdrantStore, EmbeddingService, and rrf_fuse.
   Embeds all queries in small batches once to avoid redundant API calls.
2. Built-in `sample_corpus_v2` (recall_cases_v2.jsonl) and `long_doc_corpus` (recall_long_doc_cases.jsonl)
   offline FTS5 baselines.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts._eval_common import (  # noqa: E402
    build_workspace_from_corpus,
    reset_rag_runtime_caches,
)
from rag.embedding_service import EmbeddingService  # noqa: E402
from rag.embedding_signature import mismatch_reason  # noqa: E402
from rag.hybrid import HybridRetriever  # noqa: E402
from rag.qdrant_store import release_shared_qdrant_store, shared_qdrant_store  # noqa: E402
from rag.recall_eval import (  # noqa: E402
    RetrievalHit as EvalHit,
    evaluate,
    evaluate_workspace,
    format_report,
    judge_hybrid_decision,
    load_cases,
    load_eval_config,
    normalize_source_path,
)
from rag.rrf import dedupe_hits, rrf_fuse  # noqa: E402
from rag.sqlite_store import KBSQLiteStore  # noqa: E402


def _strip_per_case(report: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    cleaned: dict[str, dict[str, Any]] = {}
    for k, v in report.items():
        cleaned[k] = {fk: fv for fk, fv in v.items() if fk != "per_case"}
    return cleaned


def _to_eval_hits(raw_hits: list[Any]) -> list[EvalHit]:
    return [
        EvalHit(
            source=normalize_source_path(str(h.source or "")),
            heading=str(getattr(h, "heading_text", "") or getattr(h, "heading", "") or ""),
            text=str(h.text or ""),
            chunk_id=str(h.chunk_id or ""),
            score=float(h.score or 0.0),
        )
        for h in raw_hits
    ]


def _embed_queries(provider: Any, queries: list[str], batch_size: int = 32) -> list[list[float]]:
    vectors: list[list[float]] = []
    for i in range(0, len(queries), batch_size):
        batch = queries[i : i + batch_size]
        embs = provider.embed(batch)
        if not embs or len(embs) != len(batch):
            raise RuntimeError(f"Embedding batch failed at offset {i}")
        vectors.extend(embs)
    return vectors


def run_note_vault_eval(
    workspace: str,
    cases_path: str,
    *,
    top_k: int = 5,
    candidate_k: int = 30,
    rrf_k: int = 60,
) -> dict[str, Any]:
    cases = load_cases(cases_path)
    config = load_eval_config()

    sqlite = KBSQLiteStore(workspace, check_same_thread=False)
    sqlite.init_db()
    qdrant = shared_qdrant_store(workspace, config)
    embedding = EmbeddingService(config)
    provider = embedding.provider
    model_info = embedding.get_model_info()
    sig_reason = mismatch_reason(workspace, model_info)

    vec_available = False
    query_vectors: dict[str, list[float]] = {}
    embed_elapsed_s = 0.0

    if provider is not None and not sig_reason and provider.is_available():
        t0 = time.monotonic()
        unique_queries = list(dict.fromkeys(c.query for c in cases))
        vecs = _embed_queries(provider, unique_queries, batch_size=32)
        embed_elapsed_s = round(time.monotonic() - t0, 3)
        query_vectors = dict(zip(unique_queries, vecs))
        vec_available = True
    else:
        print(
            f"[warn] vector leg unavailable: sig_reason={sig_reason!r} "
            f"provider={model_info.get('name')!r} reason={model_info.get('reason')!r}",
            file=sys.stderr,
        )

    helper = HybridRetriever(sqlite, qdrant, None, config)
    fts_cache: dict[str, list[Any]] = {}
    vec_cache: dict[str, list[Any]] = {}

    def get_fts(query: str) -> list[Any]:
        if query not in fts_cache:
            fts_cache[query] = sqlite.search_fts5(query, top_k=candidate_k)
        return fts_cache[query]

    def get_vec(query: str) -> list[Any]:
        if query not in vec_cache:
            if not vec_available:
                vec_cache[query] = []
            else:
                hits = qdrant.search(query_vectors[query], top_k=candidate_k)
                hits = helper._hydrate_texts(hits)
                vec_cache[query] = hits
        return vec_cache[query]

    # Define retrieval modes
    weight_configs = {
        "fts_only": None,
        "vector_only": None,
        "hybrid_v0.6_f1.0": {"vector": 0.6, "fts5": 1.0},
        "hybrid_v0.8_f1.0": {"vector": 0.8, "fts5": 1.0},
        "hybrid_v1.0_f1.0": {"vector": 1.0, "fts5": 1.0},
        "hybrid_v1.2_f1.0": {"vector": 1.2, "fts5": 1.0},
    }
    modes = list(weight_configs.keys()) if vec_available else ["fts_only"]

    def retrieve(query: str, mode: str) -> tuple[list[EvalHit], str]:
        if mode == "fts_only":
            hits = dedupe_hits(get_fts(query))[:top_k]
            return _to_eval_hits(hits), "fts_only"
        if mode == "vector_only":
            hits = dedupe_hits(get_vec(query))[:top_k]
            return _to_eval_hits(hits), "vector_only"
        weights = weight_configs[mode] or {"vector": 1.0, "fts5": 1.0}
        fused = rrf_fuse(get_vec(query), get_fts(query), k=rrf_k, weights=weights)
        fused = helper._hydrate_texts(fused)
        fused = dedupe_hits(fused)[:top_k]
        return _to_eval_hits(fused), "hybrid"

    report = evaluate(cases, retrieve, modes=modes, k=top_k)

    # Breakdown by document format on fts_only, vector_only, hybrid_v1.0_f1.0
    format_breakdown: dict[str, dict[str, Any]] = {}
    for ext_label, exts in [
        ("md", (".md",)),
        ("pdf", (".pdf",)),
        ("docx", (".docx",)),
        ("txt", (".txt",)),
    ]:
        sub_cases = [
            c for c in cases
            if any(src.lower().endswith(exts) for src in c.expect_sources)
        ]
        if not sub_cases:
            continue
        sub_modes = [m for m in ("fts_only", "vector_only", "hybrid_v1.0_f1.0") if m in modes]
        sub_rep = evaluate(sub_cases, retrieve, modes=sub_modes, k=top_k)
        format_breakdown[ext_label] = {
            "cases": len(sub_cases),
            **{
                m: {
                    "hit_at_1": round(sub_rep[m]["hit_at_1"], 4),
                    "hit_at_3": round(sub_rep[m]["hit_at_3"], 4),
                    "hit_at_5": round(sub_rep[m]["hit_at_k"], 4),
                    "mrr": round(sub_rep[m]["mrr"], 4),
                    "hits": sub_rep[m]["hits"],
                }
                for m in sub_modes
            },
        }

    decision = None
    if vec_available:
        decision = judge_hybrid_decision(report["fts_only"], report["hybrid_v1.0_f1.0"])

    # Clean up handles
    sqlite.close()
    release_shared_qdrant_store(qdrant)

    kind_counts: dict[str, int] = {}
    for c in cases:
        kind_counts[c.kind] = kind_counts.get(c.kind, 0) + 1

    return {
        "workspace": workspace,
        "cases_path": cases_path,
        "total_cases": len(cases),
        "kind_counts": kind_counts,
        "top_k": top_k,
        "candidate_k": candidate_k,
        "rrf_k": rrf_k,
        "embedding_available": vec_available,
        "embedding_model": model_info.get("model"),
        "embedding_provider": model_info.get("name"),
        "embedding_dim": model_info.get("dim"),
        "embed_queries_elapsed_s": embed_elapsed_s,
        "report": _strip_per_case(report),
        "format_breakdown": format_breakdown,
        "decision": decision,
    }


def run_builtin_fts_baseline(corpus_dir: Path, cases_path: Path, *, top_k: int = 5) -> dict[str, Any]:
    cases = load_cases(str(cases_path))
    with tempfile.TemporaryDirectory(prefix="bobodan_exp1_", ignore_cleanup_errors=True) as tmp:
        ws = build_workspace_from_corpus(corpus_dir, Path(tmp) / "ws", embedding_backend="local")
        rep = evaluate_workspace(
            str(ws),
            cases,
            modes=["hybrid"],
            k=top_k,
            config={"rag": {"embedding_backend": "local"}},
        )
        reset_rag_runtime_caches()
    return {
        "corpus": str(corpus_dir.relative_to(REPO_ROOT)),
        "cases_path": str(cases_path.relative_to(REPO_ROOT)),
        "total_cases": len(cases),
        "report": _strip_per_case({"fts_only": rep["hybrid"]}),
    }


def _build_markdown(payload: dict[str, Any]) -> str:
    nv = payload["note_vault"]
    lines = [
        "# Exp 1: 中文多格式检索评测汇总",
        "",
        f"- 真实语料：`{nv['workspace']}`（用例 `{nv['cases_path']}`，共 {nv['total_cases']} 题："
        f"{nv['kind_counts'].get('paraphrase', 0)} paraphrase / {nv['kind_counts'].get('keyword', 0)} keyword）",
        f"- Embedding：`{nv['embedding_provider']}` / `{nv['embedding_model']}`（dim={nv['embedding_dim']}，"
        f"available={nv['embedding_available']}，批量编码耗时 {nv['embed_queries_elapsed_s']}s）",
        f"- 参数：`top_k={nv['top_k']}`, `candidate_k={nv['candidate_k']}`, `rrf_k={nv['rrf_k']}`",
        "",
        "## 1. 真实语料对比与 RRF 权重消融（64 题）",
        "",
        format_report(nv["report"], k=nv["top_k"], fmt="markdown", decision=nv["decision"]),
        "",
        "## 2. 按文档格式分解（hit@5 / MRR）",
        "",
        "| 格式 | 题数 | FTS5 hit@5 | FTS5 MRR | Vector hit@5 | Vector MRR | Hybrid(1:1) hit@5 | Hybrid(1:1) MRR |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for fmt_name, row in nv["format_breakdown"].items():
        f = row.get("fts_only", {})
        v = row.get("vector_only", {})
        h = row.get("hybrid_v1.0_f1.0", {})
        lines.append(
            f"| .{fmt_name} | {row['cases']} | "
            f"{f.get('hit_at_5', 0.0):.3f} | {f.get('mrr', 0.0):.3f} | "
            f"{v.get('hit_at_5', 0.0):.3f} | {v.get('mrr', 0.0):.3f} | "
            f"{h.get('hit_at_5', 0.0):.3f} | {h.get('mrr', 0.0):.3f} |"
        )
    lines.extend([
        "",
        "## 3. 内置语料 FTS5 基线",
        "",
    ])
    for key in ("sample_corpus_v2", "long_doc_corpus"):
        b = payload["baselines"][key]
        lines.append(f"### `{key}`（{b['total_cases']} 题）")
        lines.append("")
        lines.append(format_report(b["report"], k=nv["top_k"], fmt="markdown"))
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Exp 1 Retrieval Benchmark")
    parser.add_argument("--workspace", default="note/vault")
    parser.add_argument("--cases", default="note/vault/.bobodan/eval/cases_t1_expanded.jsonl")
    parser.add_argument("--out-dir", default="thesis/eval_results/t1")
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    nv = run_note_vault_eval(args.workspace, args.cases, top_k=args.top_k)
    baselines = {
        "sample_corpus_v2": run_builtin_fts_baseline(
            REPO_ROOT / "tests" / "eval" / "sample_corpus_v2",
            REPO_ROOT / "tests" / "eval" / "recall_cases_v2.jsonl",
            top_k=args.top_k,
        ),
        "long_doc_corpus": run_builtin_fts_baseline(
            REPO_ROOT / "tests" / "eval" / "long_doc_corpus",
            REPO_ROOT / "tests" / "eval" / "recall_long_doc_cases.jsonl",
            top_k=args.top_k,
        ),
    }

    payload = {
        "note_vault": nv,
        "baselines": baselines,
    }
    json_path = out_dir / "exp1_retrieval_summary.json"
    md_path = out_dir / "exp1_retrieval_summary.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(_build_markdown(payload), encoding="utf-8")

    print(f"Saved {json_path} and {md_path}")
    print(format_report(nv["report"], k=args.top_k, fmt="text", decision=nv["decision"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
