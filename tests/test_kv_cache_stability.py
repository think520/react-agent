"""Plan A (A1–A4) byte-level KV cache stability and token-efficiency tests.

Zero live LLM calls: verifies every DeepSeek/OpenAI prefix-caching invariant
deterministically via ScriptedProvider and canonical payload serialization.
"""

from __future__ import annotations

import importlib
import json

from core.agent_loop import AgentLoop
from core.prompt_blocks import TURN_CONTEXT_START, build_kb_seed_block
from core.session import Session
from core.session_compactor import compute_sticky_compaction, structural_checkpoint
from providers.openai_compat import OpenAICompatibleProvider
from rag.citations import format_search_results
from rag.retriever import clear_retrieval_cache
from rag.sqlite_store import KBSQLiteStore, make_chunk_row
from tests.llm_fake import ScriptedProvider
from tools.rag_search import rag_search


def _canonical_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


# ---------------------------------------------------------------------------
# A1: rag_search emits single compact body instead of duplicating full JSON
# ---------------------------------------------------------------------------


def test_a1_rag_search_content_eliminates_duplicate_chunk_text(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    store = KBSQLiteStore(str(ws))
    try:
        store.init_db()
        store.upsert_document("d1", "algo/dijkstra.md", "h1", title="Dijkstra 算法", course="algo")
        body_1 = "UNIQUE_CHUNK_ALPHA: Dijkstra 算法依赖非负边权单调性，最小堆优化复杂度为 O((V+E) log V)。" * 3
        body_2 = "UNIQUE_CHUNK_BETA: 出现负权边时贪心定型失效，应改用 Bellman-Ford 检测负权环。" * 3
        store.insert_chunks([
            make_chunk_row("c1", "d1", "algo/dijkstra.md", 0, body_1, title="Dijkstra 算法", course="algo"),
            make_chunk_row("c2", "d1", "algo/dijkstra.md", 1, body_2, title="Dijkstra 算法", course="algo"),
        ])
    finally:
        store.close()

    rag_search_mod = importlib.import_module("tools.rag_search")
    monkeypatch.setattr(rag_search_mod, "_load_config", lambda: {"rag": {"embedding_backend": "local"}})

    try:
        res = rag_search("Dijkstra 非负边权 负权环", workspace=str(ws), top_k=5)
    finally:
        clear_retrieval_cache(str(ws))

    assert res.ok is True
    assert len(res.data["results"]) == 2
    assert len(res.artifacts[0]["attribution"]["sources"]) == 2

    # First line is a compact JSON metadata header without the full results payload.
    first_line = res.content.splitlines()[0]
    meta = json.loads(first_line)
    assert "results" not in meta
    assert meta["retrieval_mode"] == "fts_only"
    assert meta["hit_count"] == 2
    assert meta["evidence_status"] == "found"

    # Each chunk body appears exactly once (no JSON + formatted double copy).
    assert res.content.count("UNIQUE_CHUNK_ALPHA") == 3  # 3 repeats in body_1, once in content
    assert res.content.count("UNIQUE_CHUNK_BETA") == 3

    # Verify >= 40% reduction compared to legacy double-dump format.
    legacy_content = (
        json.dumps(res.data, ensure_ascii=False, indent=2)
        + "\n\n"
        + format_search_results(res.data["results"])
    )
    assert len(res.content) <= len(legacy_content) * 0.60, (len(res.content), len(legacy_content))


# ---------------------------------------------------------------------------
# A2: Strict append-only multi-turn prefix stability (including across reload)
# ---------------------------------------------------------------------------


def test_a2_multi_turn_prefix_is_byte_identical_across_turns_and_reload(tmp_path):
    class _DynamicMemoryInjector:
        def __init__(self) -> None:
            self.turn = 0

        def before_turn(self, _session, user_input: str) -> str:
            self.turn += 1
            return f"<!-- bobodan:confirmed-personal-knowledge -->\n记忆第{self.turn}轮：{user_input}"

    provider = ScriptedProvider([
        # Turn 1: tool call -> final answer
        {"tool": "rag_search", "args": {"query": "Dijkstra"}},
        "第一轮回答完成。",
        # Turn 2: direct answer
        "第二轮回答完成。",
        # Turn 3 (after disk save/load): direct answer
        "第三轮回答完成。",
    ])
    tools = [{
        "type": "function",
        "function": {
            "name": "rag_search",
            "description": "search",
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
        },
    }]
    session = Session.new(str(tmp_path))
    injector = _DynamicMemoryInjector()

    seed_1 = build_kb_seed_block([{"chunk_id": "c1", "document_id": "d1", "title": "算法", "text": "非负边权。"}])
    seed_2 = build_kb_seed_block([{"chunk_id": "c2", "document_id": "d1", "title": "算法", "text": "动态规划。"}])

    # Turn 1
    AgentLoop(
        provider,
        session,
        tools_schema=tools,
        request_prompt="<!-- bobodan:request-scope -->\nLesson 1 only.",
        kb_seed=seed_1,
        memory_injector=injector,
    ).run("什么是 Dijkstra？")

    # Turn 2 with different scope & memory
    AgentLoop(
        provider,
        session,
        tools_schema=tools,
        request_prompt="<!-- bobodan:request-scope -->\nLesson 2 only.",
        kb_seed=seed_2,
        memory_injector=injector,
    ).run("什么是动态规划？")

    # Persist to disk and reload before Turn 3
    session_file = tmp_path / "session.json"
    session.save_to_file(str(session_file))
    reloaded = Session.load_from_file(str(session_file))

    AgentLoop(
        provider,
        reloaded,
        tools_schema=tools,
        request_prompt="<!-- bobodan:request-scope -->\nLesson 3 only.",
        memory_injector=injector,
    ).run("对比两者。")

    assert provider.call_count == 4
    req_t1_iter1 = provider.requests[0]["messages"]
    req_t1_iter2 = provider.requests[1]["messages"]
    req_t2 = provider.requests[2]["messages"]
    req_t3 = provider.requests[3]["messages"]

    # Every call strictly extends the exact byte prefix of the previous call!
    assert _canonical_bytes(req_t1_iter2[: len(req_t1_iter1)]) == _canonical_bytes(req_t1_iter1)
    assert _canonical_bytes(req_t2[: len(req_t1_iter2)]) == _canonical_bytes(req_t1_iter2)
    assert _canonical_bytes(req_t3[: len(req_t2)]) == _canonical_bytes(req_t2)

    # All system messages stay strictly contiguous at index 0..k (zero mid-history system inserts).
    seen_non_system = False
    for msg in req_t3:
        if msg["role"] == "system":
            assert not seen_non_system, f"Mid-history system message breaks KV cache: {req_t3}"
        else:
            seen_non_system = True

    # Model saw all three turn contexts, while session.messages[*]["content"] stays clean for UI.
    assert any("Lesson 1 only." in str(m.get("content") or "") for m in req_t1_iter1)
    assert any("Lesson 2 only." in str(m.get("content") or "") for m in req_t2)
    assert any("Lesson 3 only." in str(m.get("content") or "") for m in req_t3)
    for msg in reloaded.messages:
        content = str(msg.get("content") or "")
        assert "bobodan:request-scope" not in content
        assert TURN_CONTEXT_START not in content
        assert "bobodan:confirmed-personal-knowledge" not in content


# ---------------------------------------------------------------------------
# A3: Canonical payload serialization + frozen tools_schema with ToolGate
# ---------------------------------------------------------------------------


def test_a3_openai_compat_build_payload_is_key_order_deterministic():
    provider = OpenAICompatibleProvider(
        api_key="k", model="deepseek-chat", base_url="https://api.deepseek.com/v1", provider_name="deepseek",
    )
    tools_a = [
        {"type": "function", "function": {"name": "b_tool", "parameters": {"z": 1, "a": 2}}},
        {"type": "function", "function": {"name": "a_tool", "parameters": {"y": 3, "b": 4}}},
    ]
    tools_b = [
        {"function": {"parameters": {"b": 4, "y": 3}, "name": "a_tool"}, "type": "function"},
        {"function": {"parameters": {"a": 2, "z": 1}, "name": "b_tool"}, "type": "function"},
    ]
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "a_tool", "args": {"b": 2, "a": 1}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    ]
    p1 = provider._build_payload(msgs, tools=tools_a, stream=True)
    p2 = provider._build_payload(msgs, tools=tools_b, stream=True)
    # Without passing sort_keys=True to json.dumps, Python dict order itself must already be identical!
    assert json.dumps(p1, ensure_ascii=False) == json.dumps(p2, ensure_ascii=False)
    assert p1["messages"][1]["tool_calls"][0]["function"]["arguments"] == '{"a": 1, "b": 2}'


def test_a3_frozen_tools_schema_still_blocks_disallowed_tool_via_tool_gate(tmp_path):
    """Frozen tools_schema keeps token 0 constant while allowlist_gate blocks disabled tools."""
    frozen_tools = [
        {"type": "function", "function": {"name": "rag_search", "parameters": {"type": "object"}}},
        {"type": "function", "function": {"name": "web_research", "parameters": {"type": "object"}}},
    ]
    provider = ScriptedProvider([
        {"tool": "web_research", "args": {"query": "forbidden"}},
        "已停止联网，仅基于本地资料回答。",
    ])
    session = Session.new(str(tmp_path))
    loop = AgentLoop(
        provider,
        session,
        tools_schema=frozen_tools,
        allowed_tool_names={"rag_search"},
    )
    events = list(loop.run_stream("回答问题"))

    tool_end = next(e for e in events if e["type"] == "tool_end")
    assert tool_end["tool_name"] == "web_research"
    assert tool_end["ok"] is False
    assert "unavailable" in tool_end["content"].lower()
    # Both requests sent the exact same frozen tools array.
    assert _canonical_bytes(provider.requests[0]["tools"]) == _canonical_bytes(provider.requests[1]["tools"])


# ---------------------------------------------------------------------------
# A4: Hysteresis sticky compaction pins boundary across turns + tail error check
# ---------------------------------------------------------------------------


def test_a4_sticky_compaction_keeps_prefix_stable_after_sweep(tmp_path):
    provider = ScriptedProvider([f"回答第{i}轮。" for i in range(12)])
    session = Session.new(str(tmp_path))

    # Build up turns with ~160 chars (~160 CJK tokens) each against a tight window
    # (context_window=1400, default output_reserve > 1400 -> budget=700 tokens).
    for i in range(8):
        AgentLoop(provider, session, tools_schema=[], context_window=1400).run(
            f"第{i}轮学习问题：" + ("算法复杂度分析" * 18)
        )

    assert session.compaction_cut_index > 0
    assert session.compaction_checkpoint is not None
    pinned_cut = session.compaction_cut_index
    req_before = provider.requests[-1]["messages"]

    # Next two short turns stay below high watermark -> cut_index stays pinned
    # and the entire post-compaction prefix remains byte-identical!
    AgentLoop(provider, session, tools_schema=[], context_window=1400).run("简短追问一")
    assert session.compaction_cut_index == pinned_cut
    req_after_1 = provider.requests[-1]["messages"]
    assert _canonical_bytes(req_after_1[: len(req_before)]) == _canonical_bytes(req_before)

    AgentLoop(provider, session, tools_schema=[], context_window=1400).run("简短追问二")
    assert session.compaction_cut_index == pinned_cut
    req_after_2 = provider.requests[-1]["messages"]
    assert _canonical_bytes(req_after_2[: len(req_after_1)]) == _canonical_bytes(req_after_1)


def test_a4_structural_checkpoint_catches_trailing_tool_error():
    long_output = ("正常日志行\n" * 60) + "Traceback (most recent call last):\nRuntimeError: disk full"
    cp = structural_checkpoint([
        {"role": "user", "content": "运行同步"},
        {"role": "tool", "tool_call_id": "c1", "content": long_output},
    ])
    assert "1 条工具结果异常" in cp.blockers


def test_a4_compute_sticky_compaction_never_splits_tool_group():
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "问一：" + "甲" * 300},
        {"role": "assistant", "content": "答一：" + "乙" * 300},
        {"role": "user", "content": "问二"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "rag_search", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "结果二"},
    ]
    projected, new_cut, cp = compute_sticky_compaction(
        messages, context_window=800, output_reserve=200,
    )
    assert new_cut > 0
    assert cp is not None
    roles = [m["role"] for m in projected]
    assert "tool" in roles
    tool_idx = roles.index("tool")
    assert roles[tool_idx - 1] == "assistant"
    assert projected[tool_idx - 1].get("tool_calls")


# ---------------------------------------------------------------------------
# Phase 2: 95% steady-state KV prefix cache, dedupe, batch quiz, graph, cite
# ---------------------------------------------------------------------------


def _common_prefix_len(a: bytes, b: bytes) -> int:
    limit = min(len(a), len(b))
    i = 0
    while i < limit and a[i] == b[i]:
        i += 1
    return i


def test_ten_turn_session_reaches_95pct_steady_state_prefix_reuse(tmp_path):
    from core.prompt_blocks import (
        KB_SEED_COMPACT_NOTE,
        dedupe_kb_seed_for_session,
        is_block_already_in_session,
    )

    class _ConstantMemoryInjector:
        def before_turn(self, _session, _user_input: str) -> str:
            return "<!-- bobodan:confirmed-personal-knowledge -->\n用户偏好先看直觉类比再看复杂度证明。"

    shared_hits = [
        {
            "chunk_id": "c1",
            "document_id": "d1",
            "title": "Dijkstra 算法",
            "text": "Dijkstra 算法依赖非负边权单调性，最小堆优化复杂度为 O((V+E) log V)。" * 8,
        },
        {
            "chunk_id": "c2",
            "document_id": "d1",
            "title": "Bellman-Ford 算法",
            "text": "Bellman-Ford 通过 V-1 轮松弛处理负权边，并可检测负权环。" * 8,
        },
    ]
    shared_seed = build_kb_seed_block(shared_hits, max_chars=4000)
    assert "[S" in shared_seed

    provider = ScriptedProvider([f"第{i}轮回复：基于原文说明非负边权与松弛条件。" * 6 for i in range(10)])
    session = Session.new(str(tmp_path))
    injector = _ConstantMemoryInjector()
    req_prompt = "<!-- bobodan:request-scope -->\n仅使用当前课程资料回答。"

    from scripts.eval_system_bench import SORTED_TOOLS

    for turn in range(10):
        AgentLoop(
            provider,
            session,
            tools_schema=SORTED_TOOLS,
            request_prompt=req_prompt,
            kb_seed=shared_seed,
            memory_injector=injector,
        ).run(f"第{turn + 1}轮追问：为什么这个条件重要？")

    assert provider.call_count == 10

    # Turn 1 contains full excerpt; Turn 2 compacts repeated [Sxxxxxx] chunks
    # and skips verbatim duplicate request_prompt / memory_injector blocks;
    # Turn 3..10 skip the identical compact pointer block entirely.
    t1_user_tc = session.messages[1]["turn_context"]
    t2_user_tc = session.messages[3]["turn_context"]
    t3_user_tc = session.messages[5].get("turn_context")
    assert KB_SEED_COMPACT_NOTE not in t1_user_tc
    assert KB_SEED_COMPACT_NOTE in t2_user_tc
    assert t3_user_tc is None
    assert "用户偏好先看直觉类比再看复杂度证明。" not in t2_user_tc
    assert "仅使用当前课程资料回答。" not in t2_user_tc
    assert is_block_already_in_session(injector.before_turn(session, ""), session.messages[:2])
    assert dedupe_kb_seed_for_session(shared_seed, session.messages[:2]).count(KB_SEED_COMPACT_NOTE) == 2

    # Every call strictly preserves the exact byte prefix of the previous call
    # (up to the closing JSON array bracket `]`). Tools are frozen & identical.
    prev_bytes = _canonical_bytes(provider.requests[0]["messages"])
    tools_bytes = len(_canonical_bytes(provider.requests[0]["tools"]))
    steady_ratios: list[float] = []
    for turn in range(1, 10):
        assert _canonical_bytes(provider.requests[turn]["tools"]) == _canonical_bytes(provider.requests[0]["tools"])
        curr_bytes = _canonical_bytes(provider.requests[turn]["messages"])
        shared = _common_prefix_len(prev_bytes, curr_bytes)
        assert shared == len(prev_bytes) - 1, f"Prefix broke at turn {turn + 1}"
        if turn >= 4:
            steady_ratios.append((shared + tools_bytes) / (len(curr_bytes) + tools_bytes))
        prev_bytes = curr_bytes

    avg_steady = sum(steady_ratios) / len(steady_ratios)
    assert avg_steady >= 0.945, f"Expected >= 94.5% avg steady-state prefix reuse (T5-T10), got {avg_steady:.4f}"
    assert steady_ratios[-1] >= 0.95, f"Expected >= 95% T10 prefix reuse, got {steady_ratios[-1]:.4f}"


def test_batch_quiz_pipeline_shares_prefix_and_warms_q0_first(tmp_path, monkeypatch):
    import threading
    import quiz.pipeline as pipeline

    big_chunk = "Dijkstra 算法每次选择距离最小的未访问顶点，要求边权非负，最小堆复杂度 O((V+E) log V)。" * 10
    monkeypatch.setattr(
        pipeline,
        "_explore",
        lambda **kwargs: [
            {"chunk_id": "c2", "document_id": "d1", "title": "图论", "source": "graph.md", "text": big_chunk},
            {"chunk_id": "c1", "document_id": "d1", "title": "图论", "source": "graph.md", "text": big_chunk + " 补充松弛定义。"},
        ],
    )

    distinct_stems = [
        "Dijkstra 算法要求图中的边权满足什么条件？",
        "使用最小堆优化后的时间复杂度是多少？",
        "松弛操作更新邻居距离的数学依据是什么？",
        "遇到负权边时应当改用哪种经典算法？",
    ]
    plan_json = json.dumps(
        [{"topic": f"考点{i}", "question_type": "single_choice", "difficulty": "easy"} for i in range(4)],
        ensure_ascii=False,
    )
    q_payloads = [
        json.dumps([{
            "type": "single_choice",
            "question": stem,
            "options": ["A. 选项一", "B. 选项二", "C. 选项三", "D. 选项四"],
            "answer": "B",
            "explanation": "贪心策略。",
            "concepts": ["Dijkstra"],
            "difficulty": "easy",
            "source_ids": ["S1"],
        }], ensure_ascii=False)
        for stem in distinct_stems
    ]

    llm = ScriptedProvider([plan_json, *q_payloads])
    lock = threading.Lock()
    orig_complete = llm.complete
    q0_finished = threading.Event()
    q_after_saw_q0: list[bool] = []
    quiz_calls: list[list[dict]] = []

    def _tracked_complete(messages, **kwargs):
        is_plan = pipeline.PLAN_PROMPT_MARKER in messages[-1]["content"]
        if not is_plan:
            with lock:
                idx = len(quiz_calls)
                quiz_calls.append(messages)
                if idx > 0:
                    q_after_saw_q0.append(q0_finished.is_set())
            resp = orig_complete(messages, **kwargs)
            if idx == 0:
                q0_finished.set()
            return resp
        return orig_complete(messages, **kwargs)

    llm.complete = _tracked_complete

    result = pipeline.run_question_pipeline(
        workspace=str(tmp_path),
        topic="Dijkstra",
        count=4,
        llm=llm,
    )
    assert result["ok"] is True
    assert len(result["question_ids"]) == 4
    assert len(quiz_calls) == 4
    assert all(q_after_saw_q0), "Questions 1..3 must run after Q0 warms the KV cache"

    # Byte-identical system + material prefix shared across Q1..Q4 must be >= 80%.
    base_bytes = _canonical_bytes(quiz_calls[0])
    ratios = []
    for msgs in quiz_calls[1:]:
        curr_bytes = _canonical_bytes(msgs)
        assert msgs[0]["role"] == "system"
        assert msgs[0]["content"] == quiz_calls[0][0]["content"]
        shared = _common_prefix_len(base_bytes, curr_bytes)
        ratios.append(shared / len(curr_bytes))
    assert min(ratios) >= 0.80, f"Expected >= 80% quiz prefix reuse, got {ratios}"


def test_graph_extractor_shares_system_and_section_prefix():
    from graph.extractor import ConceptExtractor

    concept_payload = json.dumps({
        "core_concepts": [
            {"name": "Dijkstra", "definition": "单源最短路", "excerpt": "Dijkstra 算法", "confidence": "high"},
            {"name": "最小堆", "definition": "优先队列", "excerpt": "最小堆优化", "confidence": "high"},
        ],
        "detail_concepts": [],
        "tags": [],
    }, ensure_ascii=False)
    rel_payload = json.dumps({
        "relationships": [
            {"from": "最小堆", "to": "Dijkstra", "rel_type": "优化", "excerpt": "最小堆优化"},
        ]
    }, ensure_ascii=False)
    llm = ScriptedProvider([concept_payload, rel_payload])

    section_text = "Dijkstra 算法利用最小堆优化可以在非负边权图中快速求解单源最短路。" * 10
    extractor = ConceptExtractor(llm)
    result = extractor.extract(
        document_id="doc1",
        document_title="图论讲义",
        document_path="graph.md",
        content=section_text,
        sections=[{"chunk_id": "s1", "heading": "第一章", "text": section_text}],
    )
    assert result["error"] is None
    assert llm.call_count >= 2
    concept_msgs = llm.requests[0]["messages"]
    rel_msgs = llm.requests[1]["messages"]
    assert concept_msgs[0]["role"] == "system"
    assert concept_msgs[0]["content"] == rel_msgs[0]["content"]
    b1 = _canonical_bytes(concept_msgs)
    b2 = _canonical_bytes(rel_msgs)
    ratio = _common_prefix_len(b1, b2) / max(len(b1), len(b2))
    assert ratio >= 0.85, f"Expected >= 85% graph prefix reuse, got {ratio:.4f}"


def test_openai_compat_canonicalizes_deeply_nested_tool_schemas():
    provider = OpenAICompatibleProvider(
        api_key="k", model="deepseek-chat", base_url="https://api.deepseek.com/v1", provider_name="deepseek",
    )
    tools_a = [{
        "type": "function",
        "function": {
            "name": "rag_search",
            "parameters": {
                "type": "object",
                "properties": {
                    "filters": {"type": "object", "properties": {"z": {"type": "string"}, "a": {"type": "integer"}}},
                    "query": {"type": "string", "description": "q"},
                },
                "required": ["query"],
            },
        },
    }]
    tools_b = [{
        "function": {
            "parameters": {
                "required": ["query"],
                "properties": {
                    "query": {"description": "q", "type": "string"},
                    "filters": {"properties": {"a": {"type": "integer"}, "z": {"type": "string"}}, "type": "object"},
                },
                "type": "object",
            },
            "name": "rag_search",
        },
        "type": "function",
    }]
    p1 = provider._build_payload([{"role": "user", "content": "hi"}], tools=tools_a)
    p2 = provider._build_payload([{"role": "user", "content": "hi"}], tools=tools_b)
    assert json.dumps(p1, ensure_ascii=False) == json.dumps(p2, ensure_ascii=False)


def test_citation_support_skips_compact_pointer_line():
    from core.prompt_blocks import KB_SEED_COMPACT_NOTE
    from service.citation_support import collect_turn_evidence_map

    full_seed = "- [S1a2b3c] 讲义 · c1：Dijkstra 算法要求边权非负，否则贪心定型失效。"
    compact_seed = f"- [S1a2b3c] 讲义 · c1：{KB_SEED_COMPACT_NOTE}"
    evidence = collect_turn_evidence_map(kb_seed=f"{full_seed}\n{compact_seed}")
    assert "S1a2b3c" in evidence
    assert evidence["S1a2b3c"].text == "Dijkstra 算法要求边权非负，否则贪心定型失效。"
    assert KB_SEED_COMPACT_NOTE not in evidence["S1a2b3c"].text

    # Compact pointer alone must NOT fabricate a fake excerpt.
    only_compact = collect_turn_evidence_map(kb_seed=compact_seed)
    assert "S1a2b3c" not in only_compact
