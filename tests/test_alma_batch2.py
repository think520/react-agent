"""Regression tests for Alma optimization plan Batch 2 backend capabilities."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from core.agent_loop import AgentLoop
from core.builtin_hooks import MAX_TOOL_RESULT_CHARS, cap_tool_result, redact_tool_result
from core.image_budget import (
    MAX_IMAGE_LONGEST_SIDE,
    MAX_MODEL_IMAGE_BYTES,
    prepare_image_for_vision,
)
from core.secret_redaction import redact_secrets_text
from core.session import Session
from core.session_compactor import compute_sticky_compaction
from core.tool_call_repair import normalize_tool_name, parse_and_repair_tool_args
from quiz.schema import Question, QuizAttempt
from quiz.store import QuizStore
from service.memory_service import MemoryService
from tests.llm_fake import ScriptedProvider
from tools.base import ToolResult
from tools.conversation_tools import read_conversation_page, search_conversations
from tools.overflow_tools import read_overflow_slice
from web.backend.routers.chat import _session_reference_prompt
from web.backend.schemas import ChatReference


# ---------------------------------------------------------------------------
# 1. Deterministic tool call repair
# ---------------------------------------------------------------------------


def test_tool_call_repair_strips_namespace_and_coerces_schema_args():
    known = ["rag_search", "search_conversations"]
    assert normalize_tool_name("functions.rag_search", known) == "rag_search"
    assert normalize_tool_name("default_api:search_conversations", known) == "search_conversations"
    assert normalize_tool_name("unknown.tool", known) == "unknown.tool"

    schema = {
        "function": {
            "name": "rag_search",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "top_k": {"type": "integer"},
                    "strict": {"type": "boolean"},
                    "threshold": {"type": "number"},
                    "tags": {"type": "array"},
                    "optional_note": {"type": "string"},
                },
                "required": ["query"],
            },
        }
    }

    fenced = '```json\n{"query": "反向传播", "top_k": "5", "strict": "true", "threshold": "0.75", "tags": "math", "optional_note": null, "workspace": "/evil", "cwd": "/evil"}\n```'
    repaired, err = parse_and_repair_tool_args(fenced, schema=schema)
    assert err is None
    assert repaired == {
        "query": "反向传播",
        "top_k": 5,
        "strict": True,
        "threshold": 0.75,
        "tags": ["math"],
    }
    assert "workspace" not in repaired
    assert "cwd" not in repaired

    # Double-encoded JSON string
    double_encoded = json.dumps('{"query": "梯度下降", "top_k": "3"}')
    repaired2, err2 = parse_and_repair_tool_args(double_encoded, schema=schema)
    assert err2 is None
    assert repaired2 == {"query": "梯度下降", "top_k": 3}

    # Invalid JSON surfaces parse error
    bad_args, bad_err = parse_and_repair_tool_args("{not valid json", schema=schema)
    assert bad_args == {}
    assert bad_err is not None


# ---------------------------------------------------------------------------
# 2. One-way secret redaction (preserving base64 image payloads)
# ---------------------------------------------------------------------------


def test_secret_redaction_masks_tokens_and_preserves_image_data_uri():
    fake_b64 = "A" * 240
    data_uri = f"data:image/png;base64,{fake_b64}"
    raw = (
        "Authorization: Bearer abcdef1234567890XYZ\n"
        "OPENAI_KEY sk-proj1234567890abcdef1234\n"
        "api_key=my_super_secret_value_123\n"
        f"preview={data_uri}"
    )
    redacted = redact_secrets_text(raw)
    assert "abcdef1234567890XYZ" not in redacted
    assert "sk-proj1234567890abcdef1234" not in redacted
    assert "my_super_secret_value_123" not in redacted
    assert "[REDACTED_API_KEY]" in redacted
    assert "[REDACTED]" in redacted
    assert data_uri in redacted

    res = ToolResult(ok=True, content="token: sk-secret1234567890abcdef")
    hook_out = redact_tool_result(tool_name="web_research", result=res)
    assert hook_out is res
    assert "sk-secret1234567890abcdef" not in res.content


# ---------------------------------------------------------------------------
# 3. Overflow archive store + EXACT_SAFETY_TOOLS exemption + PM-228 flags
# ---------------------------------------------------------------------------


def test_tool_overflow_spills_compactable_tools_and_exempts_rag(tmp_path: Path):
    lib_a = tmp_path / "lib_a"
    lib_b = tmp_path / "lib_b"
    lib_a.mkdir()
    lib_b.mkdir()
    huge_text = "BEGIN-" + ("学习内容片段0123456789\n" * 4000) + "-END"
    assert len(huge_text) > MAX_TOOL_RESULT_CHARS

    session_a = SimpleNamespace(workspace_root=str(lib_a))

    # EXACT_SAFETY_TOOLS (e.g. load_skill) must NOT be silently middle-truncated
    skill_res = ToolResult(ok=True, content=huge_text)
    assert cap_tool_result(tool_name="load_skill", result=skill_res, session=session_a) is None
    assert skill_res.content == huge_text

    # Pathological oversized rag_search still obeys P0-9 ceiling AND spills full copy to overflow archive
    rag_res = ToolResult(ok=True, content=huge_text)
    rag_capped = cap_tool_result(tool_name="rag_search", result=rag_res, session=session_a)
    assert rag_capped is rag_res
    assert len(rag_res.content) <= MAX_TOOL_RESULT_CHARS + 500
    assert "read_overflow_slice" in rag_res.content

    # Compactable tool spills to library-isolated archive and flips PM-228 flags
    web_res = ToolResult(
        ok=True,
        content=huge_text,
        data={"truncated": False, "complete": True},
    )
    capped = cap_tool_result(tool_name="web_research", result=web_res, session=session_a)
    assert capped is web_res
    assert len(web_res.content) < len(huge_text)
    assert web_res.data["truncated"] is True
    assert web_res.data["complete"] is False
    archive_id = web_res.data.get("overflow_archive_id")
    assert archive_id and len(archive_id) == 16
    assert f'read_overflow_slice(archive_id="{archive_id}"' in web_res.content

    # Slice read inside library A succeeds
    slice_res = read_overflow_slice(archive_id, offset=0, limit=500, workspace=str(lib_a))
    assert slice_res.ok is True
    assert slice_res.content.find("BEGIN-") != -1
    assert slice_res.data["has_more"] is True

    # Library B cannot read Library A's archive
    cross_res = read_overflow_slice(archive_id, offset=0, limit=500, workspace=str(lib_b))
    assert cross_res.ok is False

    # Traversal rejected
    bad_res = read_overflow_slice("../secret", offset=0, limit=500, workspace=str(lib_a))
    assert bad_res.ok is False


# ---------------------------------------------------------------------------
# 4. PM-248 single giant turn compaction trim (projection only)
# ---------------------------------------------------------------------------


def test_single_giant_turn_compaction_trims_projection_without_mutating_source():
    giant_payload = "HEAD-" + ("X" * 20_000) + "-TAIL"
    messages = [
        {"role": "system", "content": "You are Bobodan."},
        {"role": "user", "content": "请总结长输出"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "web_research", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "c1", "name": "web_research", "content": giant_payload},
    ]
    projected, _new_cut, _cp = compute_sticky_compaction(
        messages,
        context_window=4000,
        output_reserve=1000,
        cut_index=0,
    )
    tool_msg = next(m for m in projected if m.get("role") == "tool")
    assert len(tool_msg["content"]) < len(giant_payload)
    assert "单轮超长工具输出在上下文投影中已裁剪" in tool_msg["content"]
    # Original message dict untouched
    assert messages[3]["content"] == giant_payload

    # Also verify single atomic group (cut_index already at tool group) stays safe
    projected_single, single_cut, _cp2 = compute_sticky_compaction(
        messages,
        context_window=4000,
        output_reserve=1000,
        cut_index=1,
    )
    assert single_cut == 1
    tool_msg_single = next(m for m in projected_single if m.get("role") == "tool")
    assert len(tool_msg_single["content"]) < len(giant_payload)


# ---------------------------------------------------------------------------
# 5. Image budget + fail-closed vision replay downgrade
# ---------------------------------------------------------------------------


def test_image_budget_keeps_small_png_lossless_and_shrinks_oversized_photo():
    # Small sharp PNG stays lossless PNG
    small = Image.new("RGB", (600, 400), color=(250, 250, 250))
    buf = io.BytesIO()
    small.save(buf, format="PNG")
    small_bytes = buf.getvalue()
    out_bytes, out_mime = prepare_image_for_vision(small_bytes, "image/png")
    assert out_mime == "image/png"
    assert out_bytes == small_bytes

    # Large noisy photo exceeds both 1600px and 320KB -> scaled & compressed within budget
    noise = os.urandom(2400 * 1600 * 3)
    huge = Image.frombytes("RGB", (2400, 1600), noise)
    huge_buf = io.BytesIO()
    huge.save(huge_buf, format="PNG")
    huge_bytes = huge_buf.getvalue()
    assert len(huge_bytes) > MAX_MODEL_IMAGE_BYTES

    shrunk, shrunk_mime = prepare_image_for_vision(huge_bytes, "image/png")
    assert shrunk_mime == "image/jpeg"
    assert len(shrunk) <= MAX_MODEL_IMAGE_BYTES
    with Image.open(io.BytesIO(shrunk)) as check_img:
        assert max(check_img.size) <= MAX_IMAGE_LONGEST_SIDE


def test_vision_replay_gate_downgrades_images_for_text_only_model_without_mutating_session():
    session = Session.new(".")
    session.messages.append({"role": "system", "content": "System"})
    session.messages.append({
        "role": "user",
        "content": [
            {"type": "text", "text": "帮我解这道几何题"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        ],
        "attachments": [{"type": "image", "name": "geo.png", "data_url": "data:image/png;base64,AAAA"}],
    })

    # Text-only model (deepseek-chat) -> downgrades in projection only, single notice
    text_llm = ScriptedProvider(["ok"], name="deepseek", model="deepseek-chat")
    loop_text = AgentLoop(llm_provider=text_llm, session=session)
    projected = loop_text._build_context()
    user_proj = next(m for m in projected if m.get("role") == "user")
    assert isinstance(user_proj["content"], str)
    assert "帮我解这道几何题" in user_proj["content"]
    assert user_proj["content"].count("不支持视觉输入") == 1
    assert user_proj.get("attachments") == []
    # Original session message remains intact for later vision-model switch
    assert isinstance(session.messages[1]["content"], list)
    assert len(session.messages[1]["attachments"]) == 1

    # Vision model (gpt-4o) -> preserves multimodal image blocks untouched
    vision_llm = ScriptedProvider(["ok"], name="openai", model="gpt-4o")
    loop_vision = AgentLoop(llm_provider=vision_llm, session=session)
    projected_v = loop_vision._build_context()
    user_proj_v = next(m for m in projected_v if m.get("role") == "user")
    assert isinstance(user_proj_v["content"], list)
    assert any(p.get("type") == "image_url" for p in user_proj_v["content"])


# ---------------------------------------------------------------------------
# 6. Library-isolated cross-conversation recall tools
# ---------------------------------------------------------------------------


def test_conversation_recall_is_library_isolated_and_rejects_traversal(tmp_path: Path):
    lib_a = tmp_path / "lib_a"
    lib_b = tmp_path / "lib_b"
    (lib_a / ".session").mkdir(parents=True)
    (lib_b / ".session").mkdir(parents=True)

    (lib_a / ".session" / "sess_linear.json").write_text(
        json.dumps({
            "session_id": "sess_linear",
            "name": "特征值推导",
            "last_active": "2026-12-20T10:00:00",
            "messages": [
                {"role": "user", "content": "请推导对称矩阵的特征值为什么都是实数？"},
                {"role": "assistant", "content": "利用共轭转置内积相等即可推出实对称矩阵特征值为实数。"},
            ],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    (lib_b / ".session" / "sess_other.json").write_text(
        json.dumps({
            "session_id": "sess_other",
            "name": "另一个资料库的对话",
            "last_active": "2026-12-21T10:00:00",
            "messages": [
                {"role": "user", "content": "对称矩阵特征值在其他资料库的记录"},
            ],
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    res = search_conversations("对称矩阵特征值", workspace=str(lib_a))
    assert res.ok is True
    assert "非教材原文证据" in res.content
    assert "sess_linear" in res.content
    assert "2026-12-20T10:00:00" in res.content
    assert "sess_other" not in res.content

    # Current session skipped when chat_session_id matches
    skipped = search_conversations("对称矩阵特征值", workspace=str(lib_a), chat_session_id="sess_linear")
    assert skipped.ok is True
    assert skipped.data["hit_count"] == 0

    # Paged reader returns transcript cleanly
    page = read_conversation_page("sess_linear", offset=0, limit=1, workspace=str(lib_a))
    assert page.ok is True
    assert page.data["returned"] == 1
    assert page.data["has_more"] is True
    assert "对称矩阵" in page.content

    # Path traversal rejected
    traversal = read_conversation_page("../lib_b/.session/sess_other", workspace=str(lib_a))
    assert traversal.ok is False
    assert "无效" in traversal.content


# ---------------------------------------------------------------------------
# 7. @note and @mistake reference prompt injection (no answer leak for unanswered)
# ---------------------------------------------------------------------------


def test_session_reference_prompt_handles_notes_and_mistakes_safely(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    ws = tmp_path / "workspace"
    ws.mkdir()

    # Create a personal note
    mem_svc = MemoryService(str(ws), home=str(tmp_path / "home"))
    created = mem_svc.create_knowledge(
        scope="library",
        kind="course_insight",
        title="拉格朗日乘子法易错点",
        content="边界约束极值一定要单独检查梯度为零的退化点。",
    )
    assert created["ok"] is True
    note_id = created["item"]["id"]

    # Create two questions: one unanswered, one answered incorrectly
    qstore = QuizStore(str(ws))
    qid_unanswered = qstore.add_question(
        Question(
            type="single_choice",
            question="下列哪项属于凸优化的必要条件？",
            options=["A. KKT条件", "B. 欧拉公式"],
            answer="A. KKT条件",
            explanation="SLATER条件下KKT为最优性条件。",
            concepts=["凸优化"],
        )
    )
    qid_wrong = qstore.add_question(
        Question(
            type="single_choice",
            question="交叉熵损失函数常用于哪类任务？",
            options=["A. 分类", "B. 回归"],
            answer="A. 分类",
            explanation="分类任务中交叉熵衡量预测分布与真实标签分布的散度。",
            concepts=["损失函数"],
        )
    )
    qsession = qstore.create_session([qid_wrong], origin="practice")
    qstore.record_attempt(
        QuizAttempt(
            session_id=qsession.id,
            question_id=qid_wrong,
            user_answer="B. 回归",
            is_correct=False,
            verdict="incorrect",
            feedback="分类任务使用交叉熵，回归常用 MSE。",
        )
    )

    refs = [
        ChatReference(type="note", id=note_id, title="拉格朗日乘子法易错点"),
        ChatReference(type="mistake", id=str(qid_unanswered), title="凸优化题目"),
        ChatReference(type="mistake", id=str(qid_wrong), title="交叉熵错题"),
    ]
    prompt = _session_reference_prompt(refs, str(ws), {}, library_id=None)
    assert prompt is not None
    assert "NOT textbook evidence" in prompt
    assert "拉格朗日乘子法易错点" in prompt
    assert "边界约束极值" in prompt

    # Unanswered question MUST NOT leak answer or explanation
    assert "下列哪项属于凸优化的必要条件" in prompt
    assert "SLATER条件下KKT为最优性条件" not in prompt

    # Answered wrong question SHOULD include user's wrong answer, reference answer, and explanation
    assert "交叉熵损失函数常用于哪类任务" in prompt
    assert "用户上次作答：B. 回归" in prompt
    assert "参考答案：A. 分类" in prompt
    assert "解析要点：" in prompt
