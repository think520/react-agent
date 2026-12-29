"""Wave C3 regression tests for RAG pushdown, parsers/chunker/OCR cache,
quiz pipeline/evaluator/variants/notes quiz, stream watchdog, and compaction.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.session_compactor import (
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_OUTPUT_RESERVE,
    structural_checkpoint,
)
from core.stream_guard import (
    LOCAL_PROVIDER_GRACE_S,
    StreamWatchdog,
    is_local_provider,
)
from providers.errors import ProviderTimeout
from quiz.evaluator import GRADING_SYSTEM_PROMPT, QuizEvaluator
from quiz.generator import QuestionGenerator
from quiz.pipeline import build_plan
from quiz.schema import Question, QuizAttempt
from quiz.store import QuizStore
from rag.chunker_v2 import ChunkingConfig, _merge_short_chunks, _split_paragraphs
from rag.evidence_quality import assess_fts_evidence_strength
from rag.grep_retriever import GrepRetriever
from rag.ocr_deepseek import DeepSeekOCRResult, OCRPage, load_ocr_cache, save_ocr_cache
from rag.orchestrator import RetrievalOrchestrator
from rag.parsers.docx_parser import _extract_paragraph_text_with_math, _table_text
from rag.query_router import auto_route
from rag.schema import DocumentHit, HybridResult, RetrievalHit
from rag.sqlite_store import KBSQLiteStore, make_chunk_row
from service.kb_service import KBService
from tests.llm_fake import ScriptedProvider


# ── 1. RAG pushdown & retrieval quality ─────────────────────────────────────


def test_sqlite_fts5_pushdown_document_ids_and_collection(tmp_path):
    store = KBSQLiteStore(str(tmp_path))
    store.init_db()
    # Insert 25 distracting docs matching "gradient" strongly.
    for i in range(25):
        doc_id = f"noise-{i}"
        src = f"course/noise-{i}.md"
        store.upsert_document(doc_id, src, f"h{i}", title=f"Noise {i}", course="ML")
        store.insert_chunks([
            make_chunk_row(
                f"c-noise-{i}", doc_id, src, 0,
                "gradient gradient gradient gradient descent optimization",
                title=f"Noise {i}", course="ML",
            )
        ])

    # Target doc buried past top-20.
    store.upsert_document("target-1", "course/target.md", "ht", title="Target", course="ML")
    store.insert_chunks([
        make_chunk_row(
            "c-target-1", "target-1", "course/target.md", 0,
            "A brief mention of gradient here.",
            title="Target", course="ML",
        )
    ])

    # Retired wiki doc.
    store.upsert_document("wiki-1", "obsidian/wiki/concepts/grad.md", "hw", title="Wiki Grad", course="ML")
    store.insert_chunks([
        make_chunk_row(
            "c-wiki-1", "wiki-1", "obsidian/wiki/concepts/grad.md", 0,
            "gradient wiki summary gradient gradient",
            title="Wiki Grad", course="ML",
        )
    ])

    hits = store.search_fts5("gradient", top_k=5, document_ids=["target-1"])
    assert len(hits) == 1
    assert hits[0].document_id == "target-1"

    mat_hits = store.search_fts5("gradient", top_k=30, collection="material")
    assert all(h.document_id != "wiki-1" for h in mat_hits)

    wiki_hits = store.search_fts5("gradient", top_k=5, collection="wiki")
    assert [h.document_id for h in wiki_hits] == ["wiki-1"]
    store.close()


def test_sqlite_fts5_title_heading_weighted_higher(tmp_path):
    store = KBSQLiteStore(str(tmp_path))
    store.init_db()
    store.upsert_document("body-doc", "course/a.md", "h1", title="Misc Notes", course="CS")
    store.insert_chunks([
        make_chunk_row(
            "c-body", "body-doc", "course/a.md", 0,
            "Here is a long paragraph that casually mentions dijkstra once among many unrelated words.",
            title="Misc Notes", heading_text="Appendix", course="CS",
        )
    ])
    store.upsert_document("title-doc", "course/b.md", "h2", title="Dijkstra Algorithm", course="CS")
    store.insert_chunks([
        make_chunk_row(
            "c-title", "title-doc", "course/b.md", 0,
            "Shortest path computation on weighted graphs with non-negative edges.",
            title="Dijkstra Algorithm", heading_text="Dijkstra Overview", course="CS",
        )
    ])

    hits = store.search_fts5("dijkstra", top_k=5)
    assert hits[0].document_id == "title-doc"
    store.close()


def test_qdrant_search_builds_match_any_and_collection_filters():
    from rag.qdrant_store import QdrantStore

    store = QdrantStore.__new__(QdrantStore)
    store.collection = "test_col"
    import threading
    store._op_lock = threading.RLock()
    captured = {}

    def fake_query_points(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(points=[])

    store._get_client = lambda: SimpleNamespace(query_points=fake_query_points)
    store.search([0.1, 0.2], top_k=5, document_ids=["d1", "d2"], collection="material")
    qf = captured["query_filter"]
    assert qf is not None
    keys = {cond.key for cond in qf.must}
    assert keys == {"document_id", "collection"}


def test_kb_service_search_removes_old_wiki_boost(tmp_path, monkeypatch):
    storage = tmp_path / ".knowledge"
    storage.mkdir()
    db_file = storage / "knowledge.db"
    db_file.write_bytes(b"")

    store = KBSQLiteStore(str(tmp_path))
    store.init_db()
    store.upsert_document("mat-1", "course/ch1.md", "h1", title="Ch1", course="CS")
    store.upsert_document("wiki-1", "obsidian/wiki/concepts/ch1.md", "h2", title="Ch1 Wiki", course="CS")
    store.close()

    def fake_search_index_with_status(*args, **kwargs):
        return (
            [
                {"chunk_id": "m1", "source": "course/ch1.md", "text": "Original material", "score": 0.95},
                {"chunk_id": "w1", "source": "obsidian/wiki/concepts/ch1.md", "text": "Wiki page", "score": 0.50},
            ],
            {"retrieval_mode": "hybrid", "semantic_available": True, "confidence": "high"},
        )

    monkeypatch.setattr("rag.retriever.search_index_with_status", fake_search_index_with_status)
    res = KBService(str(tmp_path)).search("ch1", top_k=5)
    assert res["ok"] is True
    assert res["results"][0]["collection"] == "material"
    assert res["results"][1]["collection"] == "wiki"


@pytest.mark.parametrize(
    "query,expected",
    [
        ("C++ 引用和指针有什么区别？", "hybrid"),
        ("Python reference counting 原理是什么", "hybrid"),
        ("函数参数按引用传递会拷贝吗", "hybrid"),
        ("原文怎么说反向传播的链式法则", "directory_grep"),
        ("哪里提到梯度消失问题", "directory_grep"),
        ("Please quote from lecture 3", "directory_grep"),
    ],
)
def test_query_router_narrows_reference_patterns(query, expected):
    assert auto_route(query) == expected


def test_orchestrator_directory_grep_falls_back_to_hybrid():
    hybrid_hit = RetrievalHit(
        chunk_id="h1", document_id="d1", source="course/lec1.pdf",
        text="Backpropagation applies the chain rule.", score=0.9, retrievers=["fts5"],
    )
    hybrid = MagicMock()
    hybrid.search.return_value = HybridResult(
        top_chunks=[hybrid_hit],
        all_chunk_hits=[hybrid_hit],
        vector_hits=[],
        fts_hits=[hybrid_hit],
        vector_available=False,
    )
    directory = MagicMock()
    directory.search.return_value = [
        DocumentHit(document_id="d1", source="course/lec1.pdf", title="Lec1", score=0.9)
    ]
    grep = MagicMock()
    grep.search.return_value = []  # simulate literal miss on PDF

    orch = RetrievalOrchestrator(hybrid, directory, grep)
    result = orch.search("原文怎么说反向传播", mode="directory_grep", top_k=5)
    assert len(result.hits) == 1
    assert result.hits[0].chunk_id == "h1"
    assert result.fallback_from == "directory_grep"


def test_grep_retriever_searches_indexed_chunks_for_binary_doc(tmp_path):
    pdf_path = tmp_path / "lecture.pdf"
    pdf_path.write_bytes(b"%PDF-1.7\x00binary content")

    store = KBSQLiteStore(str(tmp_path))
    store.init_db()
    store.upsert_document("d-pdf", "lecture.pdf", "hp", title="Lecture", path=str(pdf_path))
    store.insert_chunks([
        make_chunk_row(
            "c-pdf-1", "d-pdf", "lecture.pdf", 0,
            "注意力机制通过 Query、Key、Value 计算权重。" * 15,
            title="Lecture", heading_text="Transformer",
        )
    ])

    retriever = GrepRetriever(str(tmp_path), sqlite_store=store)
    hits = retriever.search(
        "注意力机制",
        documents=[DocumentHit(document_id="d-pdf", source="lecture.pdf", title="Lecture", path=str(pdf_path))],
    )
    assert len(hits) >= 1
    assert "注意力机制" in hits[0].match_context
    store.close()


def test_evidence_quality_two_way_calibration():
    # Good localized hit should pass.
    status_good, _ = assess_fts_evidence_strength(
        "反向传播算法中的梯度消失问题",
        [{"text": "在深层神经网络反向传播过程中，链式法则连乘可能导致梯度消失。", "score": 8.0}],
    )
    assert status_good == "found"

    # Noisy weak hit matching only 1 of 2 ASCII terms with zero CJK overlap should be weak_hit.
    status_bad, _ = assess_fts_evidence_strength(
        "使用 Kubernetes 和 Terraform 部署量子集群",
        [{"text": "Kubernetes 是一个容器编排系统，与常规教学内容无关。", "score": 1.2}],
    )
    assert status_bad == "weak_hit"


# ── 2. Parsers, Chunker & OCR Cache ─────────────────────────────────────────


def test_docx_table_text_outputs_gfm_table():
    fake_table = SimpleNamespace(rows=[
        SimpleNamespace(cells=[SimpleNamespace(text="名称"), SimpleNamespace(text="复杂度")]),
        SimpleNamespace(cells=[SimpleNamespace(text="Dijkstra"), SimpleNamespace(text="O(E log V)")]),
    ])
    md = _table_text(fake_table)
    lines = md.splitlines()
    assert lines[0] == "| 名称 | 复杂度 |"
    assert lines[1] == "| --- | --- |"
    assert lines[2] == "| Dijkstra | O(E log V) |"


def test_docx_omath_converted_to_latex():
    from xml.etree import ElementTree as ET

    xml = """
    <w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
         xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">
      <w:r><w:t>公式：</w:t></w:r>
      <m:oMath>
        <m:f>
          <m:num><m:r><m:t>a</m:t></m:r></m:num>
          <m:den><m:sSup><m:e><m:r><m:t>b</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup></m:den>
        </m:f>
      </m:oMath>
    </w:p>
    """
    el = ET.fromstring(xml)
    fake_para = SimpleNamespace(_element=el, text="公式：")
    extracted = _extract_paragraph_text_with_math(fake_para)
    assert r"\frac{a}{b^{2}}" in extracted
    assert "$" in extracted


def test_chunker_v2_single_newline_preserves_code_and_math():
    text = (
        "第一行说明\n"
        "```python\n"
        "def f(x):\n"
        "    return x * 2\n"
        "```\n"
        "第二行说明\n"
        "$$\n"
        "E = mc^2\n"
        "$$\n"
        "第三行说明"
    )
    parts = _split_paragraphs(text)
    assert any("def f(x):" in p and "return x * 2" in p for p in parts)
    assert any("E = mc^2" in p and p.startswith("$$") and p.endswith("$$") for p in parts)


def test_chunker_v2_merge_short_chunks_preserves_end_metadata():
    chunks = [
        {"heading_path": ["H1"], "text": "短", "char_end": 10, "page_start": 1, "page_end": 1, "slide_start": 1, "slide_end": 1},
        {"heading_path": ["H1"], "text": "第二段较长内容", "char_end": 50, "page_start": 2, "page_end": 3, "slide_start": 2, "slide_end": 4},
    ]
    merged = _merge_short_chunks(chunks, ChunkingConfig(min_chars=100))
    assert len(merged) == 1
    assert merged[0]["page_start"] == 1
    assert merged[0]["page_end"] == 3
    assert merged[0]["slide_start"] == 1
    assert merged[0]["slide_end"] == 4


def test_ocr_cache_round_trip(tmp_path):
    result = DeepSeekOCRResult(
        ocr_id="ocr-test-1",
        purpose="rich_layout_recognition",
        page_count=1,
        pages=[OCRPage(index=0, text="# 第1页\n识别正文", finish_reason="stop")],
    )
    saved = save_ocr_cache(str(tmp_path), "abc123def456", "rich_layout_recognition", result)
    assert saved is not None and saved.is_file()
    loaded = load_ocr_cache(str(tmp_path), "abc123def456", "rich_layout_recognition")
    assert loaded is not None
    assert len(loaded.pages) == 1
    assert loaded.ocr_id == "ocr-test-1"
    assert "识别正文" in loaded.pages[0].text


# ── 3. Quiz Pipeline, Evaluator, Variant Resolution & Notes Quiz ────────────


def test_quiz_variant_resolution_and_recent_stems(tmp_path):
    store = QuizStore(str(tmp_path))
    orig_id = store.add_question(Question(
        type="single_choice", question="原题：什么是梯度下降？", options=["A. 1", "B. 2"], answer="A"
    ))
    session = store.create_session([orig_id])
    store.record_attempt(QuizAttempt(
        session_id=session.id, question_id=orig_id, user_answer="B", is_correct=False,
        verdict="incorrect", answered_at="2026-12-29T00:00:00+00:00",
    ))
    assert any(w["question_id"] == orig_id for w in store.get_wrong_answers())

    var_id = store.add_question(Question(
        type="single_choice", question="变式：梯度下降沿哪一方向更新？",
        options=["A. 负梯度", "B. 正梯度"], answer="A", variant_of=orig_id,
    ))
    session2 = store.create_session([var_id])
    store.record_attempt(QuizAttempt(
        session_id=session2.id, question_id=var_id, user_answer="A", is_correct=True,
        verdict="correct", answered_at="2026-12-29T00:05:00+00:00",
    ))
    # Original wrong question is automatically resolved from the wrong book.
    assert all(w["question_id"] != orig_id for w in store.get_wrong_answers())
    stems = store.list_recent_stems(limit=5)
    assert len(stems) == 2


def test_quiz_evaluator_localizes_bool_and_splits_system_user_with_explanation():
    ev = QuizEvaluator()
    ok, fb = ev._evaluate_true_false(Question(type="true_false", answer="false"), "true")
    assert ok is False
    assert "错误" in fb and "false" not in fb.lower()

    provider = ScriptedProvider([json.dumps({"verdict": "correct", "feedback": "要点齐全"})])
    ev_llm = QuizEvaluator(provider)
    is_ok, _, verdict = ev_llm._evaluate_short_answer(
        Question(
            type="short_answer",
            question="简述 BFS",
            answer="按层遍历",
            explanation="利用队列先进先出实现层级扩展。",
        ),
        "用队列一层一层搜索",
    )
    assert is_ok is True and verdict == "correct"
    sent = provider.last_messages()
    assert sent[0]["role"] == "system"
    assert sent[0]["content"] == GRADING_SYSTEM_PROMPT
    assert "利用队列先进先出实现层级扩展" in sent[1]["content"]


def test_generate_from_notes_tags_personal_note(tmp_path):
    provider = ScriptedProvider([json.dumps([{
        "type": "single_choice",
        "question": "笔记中提到的核心技巧是什么？",
        "options": ["A. 记忆化", "B. 暴力", "C. 排序", "D. 哈希"],
        "answer": "A",
        "explanation": "来自个人笔记。",
        "concepts": ["动态规划"],
        "difficulty": "easy",
        "source_ids": ["N1"],
    }])])
    gen = QuestionGenerator(str(tmp_path), provider)
    qs = gen.generate_from_notes([{"title": "DP 笔记", "text": "核心技巧是记忆化搜索。"}], count=1)
    assert len(qs) == 1
    assert qs[0].attribution_kind == "personal_note"
    assert qs[0].sources[0]["source_kind"] == "personal_note"


def test_build_plan_includes_outline_weak_concepts_and_avoid_stems():
    provider = ScriptedProvider([json.dumps([
        {"topic": "链式法则", "question_type": "short_answer", "difficulty": "medium"}
    ])])
    items, source = build_plan(
        "反向传播",
        1,
        llm=provider,
        outline=["前向传播", "反向传播"],
        weak_concepts=["梯度消失"],
        avoid_stems=["旧题：什么是前向传播？"],
    )
    prompt_text = provider.last_messages()[0]["content"]
    assert source == "llm" and len(items) == 1
    assert "前向传播 / 反向传播" in prompt_text
    assert "梯度消失" in prompt_text
    assert "旧题：什么是前向传播？" in prompt_text


# ── 4. Stream Watchdog & Compaction ─────────────────────────────────────────


def test_stream_watchdog_pauses_during_confirm_and_extends_local_grace():
    now = [0.0]
    wd = StreamWatchdog(connect_timeout=10.0, idle_timeout=20.0, clock=lambda: now[0])
    wd.mark_started()
    now[0] = 5.0
    wd.beat()

    # Wait 60s while paused for HTTP 409 confirmation card — must NOT timeout.
    with wd.paused():
        now[0] = 65.0
        wd.check()

    # Immediately after resume, elapsed active time is still ~5s < 20s.
    wd.check()
    # Now exceed active idle timeout.
    now[0] = 90.0
    with pytest.raises(ProviderTimeout):
        wd.check()

    assert is_local_provider(SimpleNamespace(name="ollama", base_url="http://127.0.0.1:11434"))
    local_wd = StreamWatchdog(is_local=True)
    assert local_wd.idle_timeout >= LOCAL_PROVIDER_GRACE_S


def test_session_compactor_defaults_and_preserves_facts():
    assert DEFAULT_CONTEXT_WINDOW - DEFAULT_OUTPUT_RESERVE >= 40000
    dropped = [
        {"role": "user", "content": "请解释 Dijkstra 算法是否支持负权边"},
        {"role": "assistant", "content": "结论：Dijkstra 算法不支持负权边 [S1a2b3c]，因为贪心松弛假设边权非负。"},
    ]
    cp = structural_checkpoint(dropped)
    assert "Dijkstra" in cp.goal
    assert "不支持负权边" in cp.progress


def test_guarded_provider_enforces_watchdog_check():
    from core.stream_guard import GuardedProvider
    from providers.types import LLMStreamChunk

    now = [0.0]
    wd = StreamWatchdog(connect_timeout=5.0, idle_timeout=10.0, clock=lambda: now[0])

    def slow_stream(messages, tools=None):
        yield LLMStreamChunk(content_delta="first")
        now[0] = 25.0  # exceed idle timeout before second chunk
        yield LLMStreamChunk(content_delta="second")

    inner = SimpleNamespace(
        name="cloud",
        model="m",
        complete=lambda *a, **k: None,
        complete_stream=slow_stream,
    )
    guarded = GuardedProvider(inner, watchdog=wd)
    gen = guarded.complete_stream([{"role": "user", "content": "hi"}])
    assert next(gen).content_delta == "first"
    with pytest.raises(ProviderTimeout):
        next(gen)


def test_api_quiz_from_notes_accepts_frontend_payload(monkeypatch):
    from fastapi.testclient import TestClient

    from web.backend.app import create_app

    captured = {}

    def fake_generate_from_notes(self, **kwargs):
        captured.update(kwargs)
        return {
            "ok": True,
            "question_ids": [1],
            "questions": [{"id": 1, "type": "single_choice", "question": "Q", "options": ["A", "B"]}],
            "attribution_kind": "personal_note",
            "count": 1,
        }

    monkeypatch.setattr("service.quiz_service.QuizService.generate_from_notes", fake_generate_from_notes)
    client = TestClient(create_app())
    resp = client.post(
        "/api/quiz/from-notes",
        json={
            "note_ids": ["n1"],
            "anchor_ids": ["a1"],
            "document_id": "doc-1",
            "topic": None,
            "count": 3,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["attribution_kind"] == "personal_note"
    assert captured["note_ids"] == ["n1"]
    assert captured["anchor_ids"] == ["a1"]
    assert captured["document_id"] == "doc-1"
    assert captured["count"] == 3
