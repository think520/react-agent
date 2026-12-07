"""Deterministic tests for long-document corpus & RGB Chinese adapter."""

from __future__ import annotations

import json
from pathlib import Path

from rag.recall_eval import evaluate as recall_evaluate, load_cases
from scripts._eval_common import BudgetGuard, build_workspace_from_corpus
from scripts.eval_rgb_benchmark import (
    compute_rgb_metrics,
    format_rgb_report,
    load_rgb_samples,
    run_rgb_eval,
)
from service.kb_service import KBService

REPO_ROOT = Path(__file__).resolve().parents[1]
LONG_CORPUS_DIR = REPO_ROOT / "tests" / "eval" / "long_doc_corpus"
LONG_CASES_PATH = REPO_ROOT / "tests" / "eval" / "recall_long_doc_cases.jsonl"


def test_long_doc_corpus_and_40_cases_recall_eval(tmp_path):
    files = sorted(LONG_CORPUS_DIR.glob("*.md"))
    assert len(files) == 3
    for f in files:
        assert len(f.read_text(encoding="utf-8")) >= 5000

    cases = load_cases(str(LONG_CASES_PATH))
    assert len(cases) == 40
    assert sum(1 for c in cases if c.kind == "keyword") == 15
    assert sum(1 for c in cases if c.kind == "paraphrase") == 25
    assert all(c.expect_headings and c.expect_snippets for c in cases)

    ws = build_workspace_from_corpus(LONG_CORPUS_DIR, tmp_path / "long_ws", embedding_backend="local")
    kb = KBService(str(ws))
    docs = kb.list_documents(collection="material").get("documents") or []
    assert len(docs) == 3, f"expected 3 unique docs without double indexing, got {len(docs)}"

    def search_fn(query: str, mode: str) -> tuple[list[dict], str]:
        res = kb.search(
            query,
            mode=mode,
            top_k=5,
            collection="material",
            config={"rag": {"embedding_backend": "local"}},
        )
        return list(res.get("results") or []), str(res.get("retrieval_mode") or "fts_only")

    report = recall_evaluate(cases, retrieve=search_fn, modes=("hybrid",), k=5)
    summary = report["hybrid"]
    assert summary["hit_at_k"] >= 0.85
    assert summary["chunk_hit_at_k"] >= 0.65


def test_rgb_adapter_with_synthetic_fixture_and_scripted_provider(scripted_provider, tmp_path):
    rgb_dir = tmp_path / "rgb_data"
    rgb_dir.mkdir()
    (rgb_dir / "zh_refine.json").write_text(
        "\n".join([
            json.dumps({
                "id": "0",
                "query": "某城市地铁一号线全长多少公里？",
                "answer": ["32公里"],
                "positive": ["该城市地铁一号线全长32公里，设站24座。", "地铁一号线正线全长32公里。"],
                "negative": ["该市公交线路总长500公里。", "二号线正在规划中。", "三号线采用无人驾驶。", "机场快线时速120。", "城市交通满意度提升。"],
            }, ensure_ascii=False),
            json.dumps({
                "id": "1",
                "query": "2022年世界乒乓球锦标赛团体赛举办地是哪里？",
                "answer": ["成都"],
                "positive": ["2022年世乒赛团体赛在中国成都举办。", "成都成功举办了2022年世乒赛。"],
                "negative": ["巴黎举办了2024年奥运会。", "东京举办了2020年奥运会。", "北京举办了2022年冬奥会。", "杭州举办了亚运会。", "上海举办了进博会。"],
            }, ensure_ascii=False),
        ]) + "\n",
        encoding="utf-8",
    )
    (rgb_dir / "zh_int.json").write_text("", encoding="utf-8")
    (rgb_dir / "zh_fact.json").write_text("", encoding="utf-8")

    samples = load_rgb_samples(rgb_dir, noise_n=1, reject_n=1, integration_n=0, counterfactual_n=0, seed=42)
    assert len(samples) == 2

    # Grouped by variant: first all baseline samples, then all bobodan samples.
    ans_ok = "地铁一号线全长32公里，成都举办了世乒赛。"
    ans_bad = "答案是成都（或32公里）。"
    base_turns = [ans_ok if s["task"] == "noise_robust" else ans_bad for s in samples]
    bobo_turns = []
    for s in samples:
        bobo_turns.append({"tool": "rag_search", "args": {"query": s["query"]}})
        bobo_turns.append(ans_ok if s["task"] == "noise_robust" else "资料库中未找到直接依据，因此无法回答。")
    scripted_provider.queue(*base_turns, *bobo_turns)

    guarded = BudgetGuard(scripted_provider, max_calls=20)
    records = run_rgb_eval(samples, provider=guarded)
    summary = compute_rgb_metrics(records, usage=guarded.usage_summary())
    assert summary["variants"]["bobodan"]["neg_rejection_rate"] == 1.0
    assert summary["variants"]["bobodan"]["neg_overclaim_rate"] == 0.0
    assert summary["variants"]["baseline"]["neg_overclaim_rate"] == 1.0
    assert "RGB 中文公开基准测试" in format_rgb_report(summary, fmt="markdown")
