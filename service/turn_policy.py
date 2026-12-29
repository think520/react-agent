"""每一轮对话的证据策略：预检索 + 运行时响应门禁（Web 与 CLI 共用）。

以前这些函数是 ``web/backend/routers/chat.py`` 的私有函数，CLI 根本没有接：命令行对话只靠
prompt 约束，违反「evidence_policy + AgentLoop 结束前验证构成运行时证据门禁，Prompt 只是
指导」的契约（2026-11-11 审查）。现在两个入口都调 :func:`prepare_turn`。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from service.evidence_policy import (
    CitationPolicy,
    CombinedResponsePolicy,
    ConceptMapPolicy,
    InlineQuestionPolicy,
    LocalEvidencePolicy,
)
from service.kb_service import KBService

logger = logging.getLogger(__name__)


_BYPASS_PHRASES = (
    "不查资料",
    "不要查资料",
    "不用资料",
    "通用知识",
    "without searching",
    "general knowledge only",
)
_EVIDENCE_TOOL_NAMES = frozenset({"rag_search", "web_research"})


def _has_bypass_phrase(message: str) -> bool:
    normalized = (message or "").lower()
    return any(phrase in normalized for phrase in _BYPASS_PHRASES)


def requires_local_evidence(
    message: str,
    *,
    has_document_scope: bool,
) -> bool:
    normalized = (message or "").lower()
    if _has_bypass_phrase(normalized):
        return False
    map_only_phrases = (
        "知识地图里",
        "知识地图上",
        "图谱里",
        "图谱上",
        "concept map",
    )
    local_phrases = (
        "根据资料",
        "基于资料",
        "资料中",
        "原文",
        "这篇文档",
        "当前文档",
        "基于此文档",
        "我的资料",
        "课程资料",
        "according to the document",
        "based on the document",
        "my materials",
    )
    if any(phrase in normalized for phrase in local_phrases):
        return True
    if any(phrase in normalized for phrase in map_only_phrases):
        return False
    return has_document_scope


def requests_practice(message: str) -> bool:
    """True when the user is asking for questions/a quiz in this turn."""
    normalized = message.lower()
    practice_phrases = (
        "出题",
        "道题",
        "出几道",
        "练几道",
        "来点题",
        "来几道",
        "给点题",
        "做题",
        "刷题",
        "刷几道",
        "练习",
        "练一练",
        "练练",
        "测验",
        "小测",
        "自测",
        "考考我",
        "考我",
        "测测我",
        "测一测",
        "检验一下",
        "检查一下我",
        "quiz",
        "practice",
        "exercise",
        "drill me",
        "test me",
        "test my",
        "generate questions",
        "some questions",
    )
    return any(phrase in normalized for phrase in practice_phrases)


def wants_kb_seed(message: str, *, has_document_scope: bool) -> bool:
    """W1 E12：哪些轮次值得"进循环前先检索一次"（冷启动）。

    出题轮不塞（练习走服务端绑定的卡片）；其余"像在问知识"的轮次才预检索。
    """
    if requests_practice(message) or _has_bypass_phrase(message):
        return False
    if requires_local_evidence(message, has_document_scope=has_document_scope):
        return True
    text = (message or "").strip()
    if len(text) < 4:
        return False
    if "?" in text or "？" in text:
        return True
    return any(
        word in text
        for word in ("什么", "为什么", "怎么", "如何", "解释", "区别", "讲讲", "对比", "原理")
    )


def kb_seed_for(
    message: str,
    *,
    workspace: str,
    config: dict,
    has_document_scope: bool,
    document_ids: list[str] | None = None,
    preferred_document_ids: list[str] | None = None,
    top_k: int = 4,
) -> str:
    """W1 E12 / D13：进循环前的预检索。**失败就当作没有**（绝不拖垮这一轮）。

    与 ``rag_search`` 走同一条可见性路径（``KBService.search`` + ``collection="material"``
    + 本轮资料范围）：预检索块里的片段会被引用门禁当作本轮证据，范围外资料或 Wiki 页
    不能借这条路进入回答（2026-11-11 审查）。
    """
    from core.prompt_blocks import build_kb_seed_block

    if not wants_kb_seed(message, has_document_scope=has_document_scope):
        return ""
    try:
        result = KBService(workspace).search(
            query=message,
            top_k=top_k,
            document_ids=document_ids or None,
            preferred_document_ids=preferred_document_ids or None,
            collection="material",
            config=config,
        )
    except Exception as exc:  # pragma: no cover - 具体异常类型依检索实现而定
        logger.warning("KB seed retrieval failed: %s", exc)
        return ""
    if not result.get("ok"):
        return ""
    if result.get("evidence_status") == "weak_hit":
        return ""
    return build_kb_seed_block(result.get("results") or [])


def build_response_policies(
    message: str,
    *,
    has_document_scope: bool,
    has_kb_seed: bool = False,
) -> list:
    """组装这一轮要挂的响应策略（W1 E13）。

    - 本地证据 / 概念地图策略仍按语义触发（它们问的是"这一轮该不该用资料或图谱"）。
    - **出题卡防绕过（防线②）无条件挂载**：它检测的是**模型输出**（纯文本 A/B/C 收尾），
      而旧实现把挂载挂在用户措辞上 —— 措辞表漏了就能绕过。现在措辞只决定**灵敏度**：
      明确要题时用宽松判定，否则用严格判定（成组短选项在结尾且上下文在提问）。
    """
    policies: list = []
    if requires_local_evidence(message, has_document_scope=has_document_scope):
        policies.append(LocalEvidencePolicy(has_kb_seed=has_kb_seed))
    policies.append(InlineQuestionPolicy(strict=not requests_practice(message)))
    operation = required_concept_map_operation(message)
    if operation:
        policies.append(ConceptMapPolicy(operation))
    return policies


def required_concept_map_operation(message: str) -> str | None:
    normalized = message.lower()
    map_phrases = (
        "知识地图",
        "知识图谱",
        "图谱里",
        "图谱上",
        "concept map",
        "knowledge graph",
    )
    if not any(phrase in normalized for phrase in map_phrases):
        return None
    path_phrases = ("路径", "怎么连接", "如何连接", "最短路", "path")
    if any(phrase in normalized for phrase in path_phrases):
        return "path"
    relationship_phrases = (
        "关系",
        "相关",
        "关联",
        "相连",
        "连接",
        "邻居",
        "周围",
        "related",
        "relationship",
        "neighbor",
    )
    if any(phrase in normalized for phrase in relationship_phrases):
        return "neighbors"
    return "query"


def paused_turn_evidence(messages: list[dict]) -> str:
    """续跑（E4 ask_user 恢复）时，暂停前那半轮已经拿到的工具结果文本与预检索块。

    续跑在 AgentLoop 里是一次新的 run，``tool_history`` 从空开始；而暂停前的 kb_seed
    与 rag_search 结果仍在会话里、模型也看得见。不把它们算进本轮证据，引用门禁就会把
    这些真实标签当成伪造的剥掉（2026-11-11 合并前审查 + Wave C1 补全 kb_seed）。
    只取最后一条用户消息及其之后的工具消息：那是同一轮；绝不收入知识地图块。
    """
    from core.prompt_blocks import extract_kb_seed

    turn_messages: list[dict] = []
    turn_user_message: dict | None = None
    for message in reversed(messages or []):
        if message.get("role") == "user":
            turn_user_message = message
            break
        turn_messages.append(message)
    turn_messages.reverse()

    call_names: dict[str, str] = {}
    for message in turn_messages:
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                cid = str(call.get("id") or "")
                fn = call.get("function") if isinstance(call.get("function"), dict) else {}
                cname = str(call.get("name") or fn.get("name") or "")
                if cid and cname:
                    call_names[cid] = cname

    tail: list[str] = []
    if turn_user_message is not None:
        for field_name in ("turn_context", "content"):
            seed_part = extract_kb_seed(str(turn_user_message.get(field_name) or ""))
            if seed_part:
                tail.append(seed_part)
    for message in turn_messages:
        if message.get("role") != "tool":
            continue
        tool_name = str(message.get("name") or call_names.get(str(message.get("tool_call_id") or ""), ""))
        # Exclude non-evidence tools (e.g. concept_map_query) so only original
        # evidence sources enter CitationPolicy._preset.
        if tool_name and tool_name not in _EVIDENCE_TOOL_NAMES:
            continue
        tail.append(str(message.get("content") or ""))
    return "\n".join(tail)


def wants_concept_map_seed(message: str) -> bool:
    """Match reviewed concept-map structure on normal study turns without touching practice/bypass turns."""
    if requests_practice(message) or _has_bypass_phrase(message):
        return False
    return len((message or "").strip()) >= 2


def concept_map_seed_for(
    message: str,
    *,
    workspace: str,
) -> tuple[str, dict[str, Any] | None]:
    """Deterministically match reviewed concept-map context; errors degrade silently to empty."""
    from core.prompt_blocks import build_concept_map_seed_block
    from service.concept_service import match_concepts_in_text_readonly

    if not wants_concept_map_seed(message):
        return "", None
    try:
        result = match_concepts_in_text_readonly(workspace, message)
    except Exception as exc:  # pragma: no cover - 读库异常不阻断主对话
        logger.warning("Concept map seed lookup failed: %s", exc)
        return "", None
    if not result.get("ok") or not result.get("matched"):
        return "", None
    concepts = result.get("concepts") or []
    if not concepts:
        return "", None
    context = {
        "operation": result.get("operation", "auto_seed"),
        "root": result.get("root"),
        "concepts": concepts,
        "relationships": result.get("relationships") or [],
    }
    return build_concept_map_seed_block(context), context


@dataclass(frozen=True)
class TurnPolicy:
    """一轮对话进入 AgentLoop 前要准备好的策略与预检索上下文。"""

    kb_seed: str
    response_guard: CombinedResponsePolicy
    concept_map_seed: str = ""
    concept_map_context: dict[str, Any] | None = None
    local_index_unavailable: bool = False


def _is_local_index_unavailable(workspace: str) -> bool:
    import os
    from knowledge.paths import knowledge_path

    if not workspace:
        return True
    return not os.path.exists(knowledge_path(workspace, "knowledge.db"))


def prepare_turn(
    message: str,
    *,
    workspace: str,
    config: dict,
    document_ids: list[str] | None = None,
    preferred_document_ids: list[str] | None = None,
    preset_evidence: str = "",
) -> TurnPolicy:
    """组装预检索块与响应门禁。

    ``preset_evidence`` 是进入本轮前就交给模型的其它证据文本（例如用户选定的网页快照），
    其中的引用标签与预检索块一起算作本轮允许引用的证据。
    """
    has_document_scope = bool(document_ids or preferred_document_ids)
    local_index_unavailable = _is_local_index_unavailable(workspace)
    kb_seed = "" if local_index_unavailable else kb_seed_for(
        message,
        workspace=workspace,
        config=config,
        has_document_scope=has_document_scope,
        document_ids=document_ids,
        preferred_document_ids=preferred_document_ids,
    )
    policies = build_response_policies(
        message,
        has_document_scope=has_document_scope,
        has_kb_seed=bool(kb_seed and kb_seed.strip()),
    )
    concept_map_seed, concept_map_context = concept_map_seed_for(
        message,
        workspace=workspace,
    )
    # W2-EVID-01：引用门禁无条件挂载（它只看回答里出现的标签）。
    # 注意：concept_map_seed 绝不进入 CitationPolicy(preset_text)，也不能替代原文证据。
    policies.append(CitationPolicy(preset_text="\n".join([kb_seed or "", preset_evidence or ""])))
    return TurnPolicy(
        kb_seed=kb_seed,
        response_guard=CombinedResponsePolicy(*policies),
        concept_map_seed=concept_map_seed,
        concept_map_context=concept_map_context,
        local_index_unavailable=local_index_unavailable,
    )
