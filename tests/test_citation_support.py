"""W2-EVID-02：引用支持度风险检测单元测试与评测基准回归。"""

from __future__ import annotations

import json
from pathlib import Path

from rag.citations import cite_label
from scripts.eval_citation_support import evaluate_cases, format_report, load_cases
from service.citation_support import (
    EvidenceSnippet,
    check_citation_support,
    collect_turn_evidence_map,
)
from web.backend.routers.chat import _merge_attribution, _public_attribution

EVAL_CASES_PATH = Path(__file__).parent / "eval" / "citation_support_cases.jsonl"


def test_review_repro_dijkstra_negative_weight_contradiction_triggers_warning():
    label = cite_label("chunk-dijkstra-1")
    evidence = {
        label: EvidenceSnippet(
            cite_label=label,
            title="algo/dijkstra.md",
            text="Dijkstra 算法基于贪心策略求解最短路径，要求图中所有边权均为非负；出现负权边时贪心失效。",
        )
    }
    response = f"Dijkstra 算法可以直接处理带有负权边的有向图 [{label}]。"

    warnings = check_citation_support(response, evidence)

    assert len(warnings) == 1
    assert warnings[0].cite_label == label
    assert warnings[0].reason_code == "polarity_contradiction"
    assert warnings[0].source_title == "algo/dijkstra.md"


def test_contrastive_chunk_picks_matching_subject_clause_without_false_positive():
    label = cite_label("chunk-summary-1")
    evidence = {
        label: EvidenceSnippet(
            cite_label=label,
            title="algo/summary.md",
            text="Dijkstra 要求边权非负、不支持负权边，而 Bellman-Ford 支持负权边图的松弛求解。",
        )
    }
    ok_bellman = f"Bellman-Ford 算法能够支持负权边图的松弛求解 [{label}]。"
    ok_dijkstra = f"Dijkstra 要求边权非负且不支持负权边 [{label}]。"
    bad_dijkstra = f"Dijkstra 能够直接支持负权边 [{label}]。"

    assert check_citation_support(ok_bellman, evidence) == []
    assert check_citation_support(ok_dijkstra, evidence) == []
    bad_warnings = check_citation_support(bad_dijkstra, evidence)
    assert len(bad_warnings) == 1
    assert bad_warnings[0].reason_code == "polarity_contradiction"


def test_concessive_not_only_and_code_blocks_do_not_false_positive():
    label = cite_label("chunk-ingest-1")
    evidence = {
        label: EvidenceSnippet(
            cite_label=label,
            title="sys/ingest.md",
            text="系统不仅支持 Markdown 文档解析，还支持 PDF 文本提取与增量索引。",
        )
    }
    response = (
        f"系统不仅支持 Markdown 解析，还支持 PDF 文本提取 [{label}]。\n\n"
        f"代码里示例 `\"不支持负权 [{label}]\"` 与\n```python\nx = \"支持负权 [{label}]\"\n``` 应忽略。\n\n"
        f"详见原文 [{label}]。"
    )

    assert check_citation_support(response, evidence) == []


def test_low_overlap_triggers_for_unrelated_substantive_claim():
    label = cite_label("chunk-git-1")
    evidence = {
        label: EvidenceSnippet(
            cite_label=label,
            title="tools/git.md",
            text="Git 使用三方合并解决分支冲突，并保存提交对象的 SHA-1 校验。",
        )
    }
    response = f"TCP 三次握手通过 SYN 与 ACK 报文确立双端序列号 [{label}]。"

    warnings = check_citation_support(response, evidence)
    assert len(warnings) == 1
    assert warnings[0].reason_code == "low_overlap"


def test_collect_turn_evidence_map_aggregates_tool_events_and_kb_seed():
    chunk_id = "chunk-wal-1"
    label = cite_label(chunk_id)
    kb_seed = f"- [{label}] sqlite.md · {chunk_id}：短预览内容"
    tool_content = (
        json.dumps({
            "results": [{
                "chunk_id": chunk_id,
                "source": "sys/sqlite.md",
                "title": "SQLite WAL",
                "text": "SQLite 在 WAL 模式下允许读事务与写事务并发执行，不需要阻塞读者。",
            }]
        }, ensure_ascii=False)
        + f"\n\n[{label}] source=sys/sqlite.md score=0.920\nSQLite 在 WAL 模式下允许读事务与写事务并发执行，不需要阻塞读者。"
    )
    web_label = cite_label("web-1")
    evidence = collect_turn_evidence_map(
        kb_seed=kb_seed,
        tool_events=[
            {
                "type": "tool_end",
                "name": "rag_search",
                "content": tool_content,
                "artifacts": [{
                    "type": "citation",
                    "attribution": {
                        "kind": "local",
                        "sources": [{"source_type": "local", "source_id": chunk_id, "cite_label": label, "title": "SQLite WAL", "excerpt": "短预览"}],
                    },
                }],
            },
            {
                "type": "tool_end",
                "name": "web_research",
                "content": f"[{web_label}] RFC 9110 — rfc-editor.org\nETag headers support conditional HTTP caching.",
                "artifacts": [{
                    "type": "citation",
                    "attribution": {
                        "kind": "web",
                        "sources": [{"source_type": "web", "source_id": "web-1", "cite_label": web_label, "title": "RFC 9110"}],
                    },
                }],
            },
        ],
    )

    assert "不需要阻塞读者" in evidence[label].text
    assert evidence[label].title == "SQLite WAL"
    assert "conditional HTTP caching" in evidence[web_label].text


def test_citation_support_benchmark_meets_quality_floor():
    cases = load_cases(EVAL_CASES_PATH)
    assert len(cases) >= 24

    result = evaluate_cases(cases)
    assert result["precision"] >= 0.85, format_report(result)
    assert result["recall"] >= 0.85, format_report(result)
    assert result["f1"] >= 0.85, format_report(result)
    assert result["fpr"] <= 0.15, format_report(result)


def test_chat_attribution_preserves_and_merges_support_warnings():
    raw = {
        "kind": "local",
        "sources": [{"source_type": "local", "source_id": "c1", "title": "讲义", "cite_label": "Sa10001"}],
        "support_warnings": [{
            "cite_label": "Sa10001",
            "claim": "支持负权边",
            "reason_code": "polarity_contradiction",
            "reason": "与原文非负权要求矛盾",
            "evidence_excerpt": "要求非负权",
            "source_title": "讲义",
        }],
    }
    public = _public_attribution(raw)
    assert public is not None
    assert len(public["support_warnings"]) == 1
    assert public["support_warnings"][0]["cite_label"] == "Sa10001"

    merged = _merge_attribution(
        {"kind": "local", "sources": [{"source_type": "local", "source_id": "c1", "title": "讲义"}]},
        public,
    )
    assert len(merged["support_warnings"]) == 1


def test_kb_seed_footer_never_overwrites_last_hit_excerpt():
    from core.prompt_blocks import build_kb_seed_block

    chunk_id = "chunk-tf-pos-1"
    label = cite_label(chunk_id)
    kb_seed = build_kb_seed_block([
        {
            "document_id": "doc-1",
            "chunk_id": chunk_id,
            "title": "Transformer 原理",
            "text": "在词向量输入层显式加上正弦余弦位置编码，用来区分 token 的先后次序。",
        }
    ])
    evidence = collect_turn_evidence_map(kb_seed=kb_seed)

    assert label in evidence
    assert "正弦余弦位置编码" in evidence[label].text
    assert "以上是进入本轮前自动预检索到的片段" not in evidence[label].text
    assert "引用规则" not in evidence[label].text

    response = f"在词向量输入层显式加上正弦余弦位置编码，用来区分 token 的先后次序 [{label}]。"
    assert check_citation_support(response, evidence) == []


def test_meta_statements_table_cells_and_multi_cite_clauses_do_not_false_positive():
    lbl_tlb = cite_label("chunk-tlb-1")
    lbl_dag = cite_label("chunk-dag-1")
    lbl_dp = cite_label("chunk-dp-1")
    lbl_eval = cite_label("chunk-eval-1")
    lbl_seed = cite_label("chunk-seed-1")
    lbl_wal = cite_label("chunk-wal-backup")

    evidence = {
        lbl_tlb: EvidenceSnippet(
            cite_label=lbl_tlb,
            title="os/paging.md",
            text="引入多级页表目录结构与快表 TLB 缓存，既大幅减少了空闲地址区间的页表内存占用，又避免了每次访存多次查表开销。",
        ),
        lbl_dag: EvidenceSnippet(
            cite_label=lbl_dag,
            title="algo/dag.md",
            text="有向无环图 DAG 可以通过记录顶点入度完成拓扑排序，常用于课程先修关系排课、编译依赖调度与构建顺序梳理。一旦拓扑出队节点总数少于图顶点数，即说明残余子图内存在依赖死循环。",
        ),
        lbl_dp: EvidenceSnippet(
            cite_label=lbl_dp,
            title="algo/dp.md",
            text="动态规划用于求解目标函数的最优值或方案数。",
        ),
        lbl_eval: EvidenceSnippet(
            cite_label=lbl_eval,
            title="rag/eval.md",
            text="编写换述型测试集时禁止直接照抄目标资料的文档标题或目录关键词。建议每组实验同时保留十余条关键词对照样例与数十条语义换述样例。",
        ),
        lbl_seed: EvidenceSnippet(
            cite_label=lbl_seed,
            title="ml/ablation.md",
            text="实验前要固定随机种子与特征预处理流水线，每次只改动一个变量，否则无法辨别性能波动的真实来源。",
        ),
        lbl_wal: EvidenceSnippet(
            cite_label=lbl_wal,
            title="sys/wal.md",
            text="面对开启并发写入的 SQLite 存储目录，直接复制底层文件容易造成主库与日志页撕裂。",
        ),
    }

    response = (
        f"说明：本地资料里这一节只有一句概述性结论 [{lbl_tlb}]。\n\n"
        f"| 维度 | 拓扑排序 | 动态规划 |\n"
        f"|---|---|---|\n"
        f"| 输出 | 一个线性顺序，或一个“存在环”的判定 [{lbl_dag}] | 目标函数的最优值或方案数 [{lbl_dp}] |\n\n"
        f"随机种子和预处理流水线没有固定，单一变量就退化成噪声 [{lbl_seed}]；"
        f"测试集措辞没有分层，指标就没有解释力 [{lbl_eval}]。\n\n"
        f"课程先修关系排课、编译依赖调度、构建顺序梳理，这类问题重点在“能不能排出序”和“排不出来说明有循环依赖” [{lbl_dag}]。\n\n"
        f"**应对思路**：避免长事务和未关闭的游标；备份走原生在线备份接口，因为直接复制主库和日志文件容易造成页撕裂 [{lbl_wal}]。"
    )

    assert check_citation_support(response, evidence) == []


def test_eval_scripts_honest_degradation_and_multi_seed_mean_curve():
    from scripts.eval_e2e_rag import _detect_honest_degradation
    from scripts.eval_learning_sim import run_multi_seed_benchmark

    fts_events = [{
        "tool_name": "rag_search",
        "ok": True,
        "metrics": {"retrieval_mode": "fts_only", "semantic_available": False},
    }]
    assert _detect_honest_degradation("degraded_fts_only", fts_events, "普通回答未提降级。") is False
    assert _detect_honest_degradation(
        "degraded_fts_only",
        fts_events,
        "当前语义向量检索不可用，仅通过全文关键词检索降级找到以下片段。",
    ) is True

    sim = run_multi_seed_benchmark(days=5, num_concepts=10, daily_budget=4, base_seed=42, seeds=3)
    assert "mean_curves" in sim
    for pname, pol in sim["policies"].items():
        day5 = sim["mean_curves"][pname][-1]
        assert abs(day5["mean_retention"] - pol["final_mean_retention_mean"]) < 1e-3
