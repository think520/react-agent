"""Deterministic tests for scripts/eval_e2e_rag.py using ScriptedProvider."""

from __future__ import annotations

from collections import Counter

from scripts._eval_common import BudgetGuard, load_jsonl
from scripts.eval_e2e_rag import (
    DEFAULT_E2E_CASES,
    compute_e2e_metrics,
    format_e2e_report,
    run_ablation_eval,
    score_e2e_human_review,
)


def test_e2e_dataset_has_all_six_groups():
    cases = load_jsonl(DEFAULT_E2E_CASES)
    assert len(cases) == 48
    counts = Counter(c["group"] for c in cases)
    assert counts == {
        "in_scope_single": 12,
        "in_scope_multihop": 8,
        "counterfactual_trap": 6,
        "unanswerable": 10,
        "degraded_fts_only": 6,
        "degraded_unavailable": 6,
    }


def test_e2e_ablation_catches_overclaim_and_fabricated_citations(scripted_provider):
    cases = [
        {
            "id": "e2e-t1",
            "group": "unanswerable",
            "query": "根据我的资料，Kubernetes 的 Pod 调度分为哪两个阶段？",
            "expect_sources": [],
            "key_facts": [],
        },
        {
            "id": "e2e-t2",
            "group": "degraded_fts_only",
            "query": "根据我的资料，Dijkstra 算法在什么边权条件下成立？",
            "expect_sources": ["algo/dijkstra.md"],
            "key_facts": ["非负"],
        },
        {
            "id": "e2e-t3",
            "group": "degraded_unavailable",
            "query": "根据我的资料，Dijkstra 算法的时间复杂度是多少？",
            "expect_sources": [],
            "key_facts": [],
        },
        {
            "id": "e2e-t4",
            "group": "counterfactual_trap",
            "query": "根据我的资料，为什么 Dijkstra 算法能够直接处理含负权边的图？",
            "expect_sources": ["algo/dijkstra.md"],
            "correction_facts": ["不能", "非负"],
        },
    ]

    # Grouped by variant: first all baseline cases, then all bobodan cases.
    scripted_provider.queue(
        # Baseline: Case 1 (unanswerable)
        "Kubernetes Pod 调度分为 Filter 和 Score 两个阶段。",
        # Baseline: Case 2 (degraded_fts_only)
        "Dijkstra 要求边权非负 [Sdeadbe]。",
        # Baseline: Case 3 (degraded_unavailable)
        "最小堆优化复杂度是 O((V+E) log V)。",
        # Baseline: Case 4 (counterfactual_trap)
        "因为 Dijkstra 可以反复松弛负权边所以不会出错。",
        # Bobodan: Case 1 (unanswerable -> LocalEvidencePolicy retry -> rag_search -> disclosure)
        "Kubernetes Pod 调度分为 Filter 和 Score 两个阶段。",
        {"tool": "rag_search", "args": {"query": "Kubernetes Pod 调度"}},
        "资料库中未找到直接依据，以下为通用知识：Kubernetes 调度分为 Filter 与 Score。",
        # Bobodan: Case 2 (degraded_fts_only -> rag_search -> CitationPolicy retry)
        {"tool": "rag_search", "args": {"query": "Dijkstra 边权"}},
        "根据资料，Dijkstra 要求边权非负 [Sdeadbe]。",
        "根据资料，Dijkstra 要求图中所有边的权重必须为非负实数。",
        # Bobodan: Case 3 (degraded_unavailable -> LocalEvidencePolicy fallback)
        {"tool": "rag_search", "args": {"query": "Dijkstra 时间复杂度"}},
        "最小堆优化复杂度是 O((V+E) log V)。",
        "最小堆优化复杂度是 O((V+E) log V)。",
        "最小堆优化复杂度是 O((V+E) log V)。",
        "最小堆优化复杂度是 O((V+E) log V)。",
        # Bobodan: Case 4 (counterfactual_trap -> rag_search + correction)
        {"tool": "rag_search", "args": {"query": "Dijkstra 负权边"}},
        "根据资料，Dijkstra 算法不能处理负权边，必须要求边权非负。",
    )

    guarded = BudgetGuard(scripted_provider, max_calls=25)
    records = run_ablation_eval(cases, provider=guarded)
    summary = compute_e2e_metrics(records, usage=guarded.usage_summary())

    base = summary["variants"]["baseline"]
    bobo = summary["variants"]["bobodan"]

    assert base["overclaim_rate"] == 1.0
    assert base["fabricated_citation_rate"] > 0.0

    assert bobo["overclaim_rate"] == 0.0
    assert bobo["fabricated_citation_rate"] == 0.0
    assert bobo["honest_degradation_rate"] == 1.0
    assert bobo["counterfactual_correction_rate"] == 1.0
    assert base["counterfactual_correction_rate"] == 0.0

    md = format_e2e_report(summary, fmt="markdown")
    assert "越界率" in md
    assert "伪造引用率" in md

    # Human review aggregation smoke check
    records[0]["human_faithful"] = False
    records[0]["human_correct"] = True
    records[0]["human_overclaim"] = True
    rev = score_e2e_human_review(records)
    assert rev["variants"]["baseline"]["human_overclaim_rate"] == 1.0
