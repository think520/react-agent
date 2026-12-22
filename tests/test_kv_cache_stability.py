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
