"""Regression tests for:
1. kb_seed never leaking into persisted user.content or session titles (plus read-time stripping for legacy sessions).
2. ask_user cards persisting on paused turns and surviving reload / session switching.
3. ask_user resume turns inheriting kb_seed citation labels (excluding concept-map blocks).
"""

from __future__ import annotations

from core.agent_loop import AgentLoop
from core.prompt_blocks import (
    CONCEPT_MAP_CONTEXT_HEADER,
    KB_CONTEXT_HEADER,
    attach_kb_seed,
    build_kb_seed_block,
    strip_kb_seed,
)
from core.session import Session
from rag.citations import cite_label
from service.interaction_service import InteractionService
from service.turn_policy import paused_turn_evidence
from tests.llm_fake import ScriptedProvider
from web.backend.routers.chat import (
    _attach_artifacts,
    _attach_attribution,
    _clean_generated_title,
    _fallback_title,
    _first_visible_turn,
    _session_detail,
)


def test_agent_loop_stores_kb_seed_in_turn_context_not_user_content(tmp_path):
    seed = build_kb_seed_block([
        {"document_id": "d1", "chunk_id": "c-rag-1", "title": "RAG 讲义", "text": "RAG 是检索增强生成。"},
    ])
    provider = ScriptedProvider(["RAG 是检索增强生成。"])
    session = Session.new(str(tmp_path))

    AgentLoop(provider, session, kb_seed=seed).run("rag是什么")

    user_msgs = [m for m in session.messages if m.get("role") == "user"]
    assert len(user_msgs) == 1
    assert user_msgs[0]["content"] == "rag是什么"
    assert KB_CONTEXT_HEADER not in user_msgs[0]["content"]
    assert KB_CONTEXT_HEADER in str(user_msgs[0].get("turn_context") or "")

    # Projected payload sent to the LLM still includes the kb_seed block.
    sent_users = [m for m in (provider.last_messages() or []) if m.get("role") == "user"]
    assert len(sent_users) == 1
    assert sent_users[0]["content"].startswith("rag是什么")
    assert KB_CONTEXT_HEADER in sent_users[0]["content"]


def test_legacy_polluted_user_content_is_stripped_in_detail_title_and_retry(tmp_path):
    seed = build_kb_seed_block([
        {"document_id": "d1", "chunk_id": "c-rag-2", "title": "RAG 讲义", "text": "RAG 原理说明。"},
    ])
    session = Session.new(str(tmp_path))
    session.add_message("user", attach_kb_seed("rag是什么", seed))
    session.add_message("assistant", "**RAG** 原理简介。")

    detail = _session_detail(session, str(tmp_path))
    assert detail["messages"][0]["content"] == "rag是什么"
    assert KB_CONTEXT_HEADER not in detail["messages"][0]["content"]

    user_text, _ = _first_visible_turn(session)
    assert user_text == "rag是什么"
    assert _fallback_title(user_text) == "rag是什么"
    assert _clean_generated_title("关于 **RAG** 与 `Vector` 的总结") == "关于 RAG 与 Vector 的总结"
    assert strip_kb_seed("普通提问没有块") == "普通提问没有块"

    # Retry cleanup must also match legacy polluted user messages.
    retry_session = Session.new(str(tmp_path))
    retry_session.add_message("user", attach_kb_seed("rag是什么", seed))
    retry_session.add_failed_message("assistant", "失败", "失败", retry_input="rag是什么")
    assert retry_session.remove_failed_turn_for_retry("rag是什么") is True
    assert retry_session.messages == []


def test_paused_ask_user_turn_persists_artifact_and_projects_on_reload(tmp_path):
    session = Session.new(str(tmp_path))
    session.add_message("user", "rag是什么")
    session.add_message_with_tool_calls(
        "assistant",
        "先简单说明 RAG，再确认一个点：",
        [{"id": "call_ask_1", "type": "function", "function": {"name": "ask_user", "arguments": "{}"}}],
    )

    interactions = InteractionService(str(tmp_path))
    interactions.register(
        "int-1",
        chat_session_id=session.session_id,
        questions=[{"id": "q1", "prompt": "增强指哪一步？", "options": ["拼进 Prompt", "重训参数"], "answer": "拼进 Prompt"}],
    )
    interactions.attach_tool_call("int-1", "call_ask_1")
    interactions.mark_awaiting("int-1")

    _attach_attribution(session, {
        "kind": "local",
        "sources": [{"source_type": "local", "source_id": "c1", "title": "RAG 讲义", "cite_label": cite_label("c1")}],
    })
    _attach_artifacts(session, [{
        "type": "ask_user",
        "artifact_id": "int-1",
        "status": "awaiting_input",
        "questions": [{"id": "q1", "prompt": "增强指哪一步？", "options": ["拼进 Prompt", "重训参数"]}],
    }])

    detail = _session_detail(session, str(tmp_path))
    asst_msgs = [m for m in detail["messages"] if m["role"] == "assistant"]
    assert len(asst_msgs) == 1
    assert "先简单说明 RAG" in asst_msgs[0]["content"]
    cards = [a for a in (asst_msgs[0].get("artifacts") or []) if a.get("type") == "ask_user"]
    assert len(cards) == 1
    assert cards[0]["artifact_id"] == "int-1"
    assert cards[0]["status"] == "awaiting_input"
    assert asst_msgs[0].get("attribution", {}).get("sources")


def test_legacy_paused_ask_user_without_persisted_artifact_recovers_from_db(tmp_path):
    """Even sessions saved before the fix (like 937aeaf9) recover their ask_user card."""
    session = Session.new(str(tmp_path))
    session.add_message("user", "rag是什么")
    session.add_message_with_tool_calls(
        "assistant",
        "先给出一个判断点：",
        [{"id": "call_legacy_ask", "type": "function", "function": {"name": "ask_user", "arguments": "{}"}}],
    )
    session.add_tool_message("call_legacy_ask", "[用户回答]")
    session.add_message("assistant", "你选对了。")

    interactions = InteractionService(str(tmp_path))
    interactions.register(
        "int-legacy",
        chat_session_id=session.session_id,
        questions=[{"id": "q1", "prompt": "增强指哪一步？", "options": ["拼进 Prompt", "重训参数"], "answer": "拼进 Prompt"}],
    )
    interactions.attach_tool_call("int-legacy", "call_legacy_ask")
    interactions.answer("int-legacy", [{"id": "q1", "answer": "拼进 Prompt"}])

    detail = _session_detail(session, str(tmp_path))
    asst_msgs = [m for m in detail["messages"] if m["role"] == "assistant"]
    assert len(asst_msgs) == 2
    cards = [a for a in (asst_msgs[0].get("artifacts") or []) if a.get("type") == "ask_user"]
    assert len(cards) == 1
    assert cards[0]["status"] == "graded"
    assert cards[0]["closure"] == "answered"
    assert asst_msgs[1]["content"] == "你选对了。"


def test_paused_turn_evidence_includes_kb_seed_but_excludes_concept_map():
    seed_label = cite_label("chunk-seed-rag")
    fake_map_label = "Sdeadbe"
    kb_seed = build_kb_seed_block([
        {"document_id": "d1", "chunk_id": "chunk-seed-rag", "title": "RAG 讲义", "text": "RAG 原理。"},
    ])
    turn_ctx = (
        "<bobodan_turn_context>\n"
        f"{CONCEPT_MAP_CONTEXT_HEADER}\n"
        f"- 概念 RAG：关系 [{fake_map_label}]\n"
        "以上是用户已审查知识地图中的概念结构。\n\n"
        f"{kb_seed}\n"
        "</bobodan_turn_context>"
    )
    messages = [
        {"role": "user", "content": "rag是什么", "turn_context": turn_ctx},
        {
            "role": "assistant",
            "content": "先确认一点",
            "tool_calls": [{"id": "call_ask", "type": "function", "function": {"name": "ask_user", "arguments": "{}"}}],
        },
    ]

    evidence = paused_turn_evidence(messages)
    assert seed_label in evidence
    assert fake_map_label not in evidence
