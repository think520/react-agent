"""Regression tests for capability-aware FTS5 weak-hit evidence gating."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

from rag.evidence_quality import assess_fts_evidence_strength, strip_retrieval_lead_in
from rag.retriever import clear_retrieval_cache
from rag.sqlite_store import KBSQLiteStore, _build_fts_query, make_chunk_row
from scripts._eval_common import build_workspace_from_corpus
from service.evidence_policy import LocalEvidencePolicy
from service.kb_service import KBService
from service.turn_policy import kb_seed_for
from tools.rag_search import rag_search


def test_strip_retrieval_lead_in_removes_boilerplate_only():
    assert strip_retrieval_lead_in("根据我的资料，MySQL InnoDB 怎么工作？") == "MySQL InnoDB 怎么工作?"
    assert strip_retrieval_lead_in("请问基于课程笔记：TCP 为什么等 2MSL？") == "TCP 为什么等 2MSL?"
    # Topic-bearing queries starting with 资料库 must not be stripped.
    assert strip_retrieval_lead_in("资料库怎么备份") == "资料库怎么备份"
    assert strip_retrieval_lead_in("资料") == "资料"
    assert "资料" not in _build_fts_query("根据我的资料，MySQL InnoDB")


def test_assess_fts_evidence_strength_separates_weak_overlap_from_real_hits():
    assert assess_fts_evidence_strength("任意查询", [])[0] == "no_hit"
    # Short queries always pass through as found.
    assert assess_fts_evidence_strength("背包", [{"text": "0-1 背包逆序遍历", "score": 3.0}])[0] == "found"

    # Out-of-domain query with ASCII technical terms missing from hit -> weak_hit.
    weak_status, _ = assess_fts_evidence_strength(
        "根据我的资料，Kubernetes 的 Pod 调度分为哪两个阶段？",
        [{"text": "DAG 拓扑排序默认用于编译依赖调度。", "score": 2.9}],
    )
    assert weak_status == "weak_hit"

    # In-domain query matching core terms -> found.
    strong_status, _ = assess_fts_evidence_strength(
        "根据我的资料，Dijkstra 算法为什么不能处理负权边？",
        [{"text": "Dijkstra 要求所有边权非负，负权边会破坏贪心单调性。", "score": 12.3}],
    )
    assert strong_status == "found"


def test_local_evidence_policy_enforces_disclosure_on_weak_hit():
    policy = LocalEvidencePolicy()
    weak_history = [{
        "name": "rag_search",
        "ok": True,
        "data": {
            "results": [{"chunk_id": "noise", "text": "无关泛词命中"}],
            "hit_count": 0,
            "evidence_status": "weak_hit",
        },
    }]
    assert policy.is_satisfied(weak_history) is False

    # Answer without no-hit disclosure must be intercepted.
    decision = policy.validate(weak_history, "Kubernetes 调度分为过滤和打分两阶段。", retry_count=0)
    assert decision.allow is False
    assert "资料库中未找到直接依据" in decision.correction_prompt

    # Explicit disclosure is allowed.
    ok_decision = policy.validate(
        weak_history,
        "资料库中未找到直接依据，以下为通用知识：Kubernetes 调度分为过滤和打分两阶段。",
        retry_count=0,
    )
    assert ok_decision.allow is True


def test_e2e_corpus_fts_only_gates_all_unanswerable_without_hurting_in_scope(tmp_path):
    corpus_dir = Path("tests/eval/sample_corpus_v2")
    cases_path = Path("tests/eval/e2e_rag_cases.jsonl")
    ws = build_workspace_from_corpus(corpus_dir, tmp_path)
    cfg = {"rag": {"embedding_backend": "local"}}
    svc = KBService(str(ws))

    cases = [
        json.loads(line)
        for line in cases_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    try:
        for case in cases:
            group = case["group"]
            if group == "degraded_unavailable":
                continue
            query = case["query"]
            res = svc.search(query=query, top_k=5, mode="hybrid", collection="material", config=cfg)
            assert res["ok"] is True
            if group == "unanswerable":
                assert res["evidence_status"] in {"weak_hit", "no_hit"}, (case["id"], res["evidence_status"], res.get("evidence_reason"))
                assert kb_seed_for(query, workspace=str(ws), config=cfg, has_document_scope=False) == ""
            else:
                assert res["evidence_status"] == "found", (case["id"], res["evidence_status"], res.get("evidence_reason"))
    finally:
        clear_retrieval_cache(str(ws))


def test_rag_search_tool_hides_weak_hit_citations_and_guides_disclosure(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    store = KBSQLiteStore(str(ws))
    try:
        store.init_db()
        store.upsert_document("d1", "algo/summary.md", "h1", title="算法总览", course="algo")
        store.insert_chunks([
            make_chunk_row(
                "c1", "d1", "algo/summary.md", 0,
                "本资料总结了排序算法稳定性与默认拓扑调度顺序。",
                title="算法总览", course="algo",
            )
        ])
    finally:
        store.close()

    rag_search_mod = importlib.import_module("tools.rag_search")
    monkeypatch.setattr(rag_search_mod, "_load_config", lambda: {"rag": {"embedding_backend": "local"}})

    try:
        tool_res = rag_search(
            query="根据我的资料，Kubernetes 的 Pod 调度分为哪两个主要阶段？默认有哪些评分插件？",
            workspace=str(ws),
        )
    finally:
        clear_retrieval_cache(str(ws))
    assert tool_res.ok is True
    assert tool_res.data["evidence_status"] == "weak_hit"
    assert tool_res.data["hit_count"] == 0
    assert tool_res.data["weak_hit_count"] >= 1
    assert tool_res.data["results"] == []
    assert tool_res.artifacts[0]["attribution"]["sources"] == []
    assert tool_res.artifacts[0]["attribution"]["status"] == "no_hit"
    assert "资料库中未找到直接依据" in tool_res.content
