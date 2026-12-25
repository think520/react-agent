"""Convert internal AgentLoop events into stable Web events.

Internal events are canonicalized through core.agent_events (AG-0.2) and then
translated here into the stable SSE event names the frontend already consumes.
The outward event names must never change.
"""

from __future__ import annotations

from typing import Any

from core.agent_events import (
    MESSAGE_DELTA,
    MESSAGE_END,
    SPECIALIST_EVENT,
    TOOL_END,
    TOOL_START,
    canonical_type,
)

_TOOL_STATUS = {
    "rag_search": "正在查找你的资料",
    "question_generate": "正在生成练习题",
    "quiz_start": "正在准备练习",
    "quiz_submit": "正在批改答案",
    "learning_path": "正在整理学习路线",
    "learning_review": "正在整理复习内容",
    "learning_progress": "正在更新学习进度",
    "obsidian_sync": "正在同步资料",
    "request_web_search": "正在确认是否需要联网补充",
    "web_research": "正在搜索并读取网页资料",
    "request_memory_confirmation": "正在整理需要你确认的记忆",
    "ask_user": "正在准备需要你选择的问题",
    "bank_overview": "正在整理题库概览",
    "bank_list": "正在翻看题库",
    "bank_bookmark": "正在更新题目收藏",
}

_TOOL_COMPLETED_STATUS = {
    "rag_search": "已找到相关本地资料",
    "question_generate": "练习题已经准备好",
    "quiz_start": "练习已经准备好",
    "web_research": "网页证据已经准备好",
    "request_web_search": "等待你确认是否联网",
    "request_memory_confirmation": "等待你确认是否记住",
    "ask_user": "等待你做出选择",
    "bank_overview": "题库概览已经整理好",
    "bank_list": "题库内容已经读取",
    "bank_bookmark": "题目收藏已经更新",
}


_TOOL_STATUS.update({
    "concept_map_query": "正在查询知识地图",
    "concept_map_status": "正在读取知识地图状态",
})
_TOOL_COMPLETED_STATUS.update({
    "concept_map_query": "知识地图关系已准备好",
    "concept_map_status": "知识地图状态已读取",
})


def to_web_events(event: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    # Canonicalize first so the adapter speaks the AG-0.2 naming contract.
    event_type = canonical_type(event.get("type"))

    if event_type == MESSAGE_DELTA:
        payload = {"content": event.get("content", "")}
        # W1 E11 / D4：narration（调工具前的过渡说明）与 finish（最终答案）分开，
        # 界面据此把过渡说明放进"过程"而不是答案正文。
        if event.get("call_role"):
            payload["call_role"] = str(event["call_role"])
        return [("message_delta", payload)]

    if event_type == TOOL_START:
        tool_name = str(event.get("tool_name", ""))
        payload: dict[str, Any] = {
            "phase": "running",
            "message": _TOOL_STATUS.get(tool_name, "正在处理"),
            "tool_name": tool_name,
        }
        if event.get("tool_call_id"):
            payload["tool_call_id"] = str(event["tool_call_id"])
        return [("status", payload)]

    if event_type == TOOL_END:
        end_payload: dict[str, Any] = {
            "phase": "completed" if event.get("ok") else "failed",
            "message": _TOOL_COMPLETED_STATUS.get(str(event.get("tool_name") or ""), "处理完成") if event.get("ok") else "处理失败",
            "tool_name": event.get("tool_name"),
            "elapsed": event.get("elapsed"),
        }
        if event.get("tool_call_id"):
            end_payload["tool_call_id"] = str(event["tool_call_id"])
        web_events: list[tuple[str, dict[str, Any]]] = [("status", end_payload)]
        for artifact in event.get("artifacts") or []:
            artifact_type = artifact.get("type")
            # 2026-10-17 死代码清理：practice / learning_update 这两个类型全仓库没有生产者
            # （grep 不到任何工具产出它们），前端也从未消费 → 不再转成独立 SSE 帧。
            # citation 例外：rag_search / web_research 真的会产出它，前端也在用。
            if artifact_type == "citation":
                web_events.append((artifact_type, artifact))
            elif artifact_type == "knowledge_context":
                web_events.append(("chat_artifact", {"artifact": artifact}))
            elif artifact_type in {"web_consent", "web_candidates", "web_evidence", "practice_ready", "memory_confirmation", "ask_user"}:
                web_events.append(("chat_artifact", {"artifact": artifact}))
        return web_events

    if event_type == MESSAGE_END:
        return []

    if event_type == SPECIALIST_EVENT:
        return []

    # W1 E11：被输出上限截断 / 续写中 —— 界面要能说清楚"这次没写完"，
    # 并在续写用尽后给一个"接着写"的入口。
    if event_type == "assistant_truncated":
        return [("answer_truncated", {
            "continuing": bool(event.get("continuing")),
            "continues": int(event.get("continues") or 0),
        })]

    # W1 E11 / D4：探索预算用尽、进入收尾 —— 复用既有 status 通道。
    if event_type == "settlement_started":
        return [("status", {
            "phase": "running",
            "message": "探索预算已用完，正在收尾（不再开新的检索）",
        })]

    return []
