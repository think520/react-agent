"""Library-isolated cross-conversation recall tools (adapted from Alma searchThread.ts).

Redline guarantees:
- Strictly scoped to the active library's `.session/` directory (zero cross-library reads).
- Explicitly labels every result as personal conversation history — NEVER satisfies
  `service/evidence_policy.py` raw textbook evidence or `[Sxxxxxx]` citation rules.
- Preserves original conversation timestamps so relative time references stay anchored.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from .base import ToolResult, register_tool

_NON_WORD_RE = re.compile(r"[^\w\u3400-\u9fff]+")
_CJK_RUN_RE = re.compile(r"[\u3400-\u9fff]+")
_TURN_CTX_RE = re.compile(r"<bobodan_turn_context>[\s\S]*?</bobodan_turn_context>", re.IGNORECASE)


def _normalize_query_tokens(text: str) -> list[str]:
    norm = unicodedata.normalize("NFKC", text or "").casefold().strip()
    if not norm:
        return []
    tokens: list[str] = []
    for raw in _NON_WORD_RE.split(norm):
        if len(raw) >= 2:
            tokens.append(raw)
    for run in _CJK_RUN_RE.findall(norm):
        if len(run) >= 2:
            for idx in range(len(run) - 1):
                tokens.append(run[idx : idx + 2])
        else:
            tokens.append(run)
    return list(dict.fromkeys(tokens))


def _clean_message_text(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = _TURN_CTX_RE.sub("", raw)
    return cleaned.strip()


def _session_dir_for(workspace: str) -> Path:
    return Path(workspace).resolve() / ".session"


def _iter_session_files(workspace: str) -> list[Path]:
    sdir = _session_dir_for(workspace)
    if not sdir.is_dir():
        return []
    files = [p for p in sdir.glob("*.json") if p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[:200]


def search_conversations(
    query: str,
    limit: int = 6,
    workspace: str = ".",
    chat_session_id: str | None = None,
) -> ToolResult:
    """Search past chat conversations inside the active library without crossing library boundaries."""
    q = (query or "").strip()
    if not q:
        return ToolResult(ok=False, content="请提供要回查历史对话的关键词。")
    tokens = _normalize_query_tokens(q)
    if not tokens:
        return ToolResult(ok=False, content="关键词过短，请提供更具体的检索词。")

    bounded_limit = max(1, min(int(limit or 6), 12))
    hits: list[dict[str, Any]] = []
    q_lower = unicodedata.normalize("NFKC", q).casefold()

    for path in _iter_session_files(workspace):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        sid = str(data.get("session_id") or path.stem)
        if chat_session_id and sid == chat_session_id:
            continue
        session_name = str(data.get("name") or "未命名对话")
        last_active = str(data.get("last_active") or data.get("created_at") or "")
        messages = data.get("messages") or []
        best_score = 0.0
        best_excerpt = ""
        best_role = ""
        best_idx = -1

        for idx, msg in enumerate(messages):
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "")
            if role not in {"user", "assistant"}:
                continue
            if role == "assistant" and msg.get("tool_calls") and not msg.get("content"):
                continue
            text = _clean_message_text(msg.get("content"))
            if not text:
                continue
            norm_text = unicodedata.normalize("NFKC", text).casefold()
            score = 0.0
            if q_lower in norm_text:
                score += 5.0
            matched_tokens = sum(1 for tok in tokens if tok in norm_text)
            if matched_tokens == 0 and score == 0:
                continue
            score += matched_tokens / max(1, len(tokens)) * 4.0
            if score > best_score:
                best_score = score
                pos = norm_text.find(q_lower)
                if pos < 0:
                    for tok in tokens:
                        pos = norm_text.find(tok)
                        if pos >= 0:
                            break
                start = max(0, (pos if pos >= 0 else 0) - 80)
                excerpt = text[start : start + 260].replace("\n", " ").strip()
                best_excerpt = ("…" if start > 0 else "") + excerpt + ("…" if start + 260 < len(text) else "")
                best_role = "用户" if role == "user" else "助手"
                best_idx = idx

        if best_score > 0:
            hits.append({
                "session_id": sid,
                "name": session_name,
                "last_active": last_active,
                "message_index": best_idx,
                "role": best_role,
                "excerpt": best_excerpt,
                "score": round(best_score, 3),
            })

    hits.sort(key=lambda item: (item["score"], item["last_active"]), reverse=True)
    selected = hits[:bounded_limit]
    if not selected:
        return ToolResult(
            ok=True,
            content=f"在当前资料库的历史对话中未找到与「{q}」相关的记录。",
            data={"query": q, "hit_count": 0, "hits": []},
        )

    lines = [
        "【个人历史对话回查结果（个人讨论记录，非教材原文证据，不可作为 [Sxxxxxx] 引用来源）】",
        f"共命中 {len(selected)} 段历史对话（如需看完整上下文可调用 read_conversation_page）：",
        "",
    ]
    for rank, item in enumerate(selected, start=1):
        ts = f" | 时间：{item['last_active']}" if item["last_active"] else ""
        lines.append(
            f"{rank}. 《{item['name']}》（session_id={item['session_id']}{ts} | 第 {item['message_index'] + 1} 条 {item['role']}）"
        )
        lines.append(f"   片段：{item['excerpt']}")
    return ToolResult(
        ok=True,
        content="\n".join(lines),
        data={"query": q, "hit_count": len(selected), "hits": selected},
    )


def read_conversation_page(
    session_id: str,
    offset: int = 0,
    limit: int = 8,
    workspace: str = ".",
) -> ToolResult:
    """Read a paged window of user/assistant turns from one historical conversation in the current library."""
    raw_id = (session_id or "").strip()
    if not raw_id or "/" in raw_id or "\\" in raw_id or ".." in raw_id or Path(raw_id).name != raw_id:
        return ToolResult(ok=False, content="无效的 session_id。")
    sdir = _session_dir_for(workspace).resolve()
    target = (sdir / f"{raw_id}.json").resolve()
    try:
        target.relative_to(sdir)
    except ValueError:
        return ToolResult(ok=False, content="无效的 session_id。")
    if not target.is_file():
        return ToolResult(ok=False, content=f"在当前资料库中找不到会话 `{raw_id}`。")
    safe_id = raw_id
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return ToolResult(ok=False, content=f"无法读取历史会话：{exc}")

    visible: list[tuple[int, str, str]] = []
    for idx, msg in enumerate(data.get("messages") or []):
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "")
        if role not in {"user", "assistant"}:
            continue
        text = _clean_message_text(msg.get("content"))
        if not text:
            continue
        visible.append((idx, "用户" if role == "user" else "助手", text[:1200]))

    total = len(visible)
    safe_offset = max(0, min(int(offset or 0), total))
    safe_limit = max(1, min(int(limit or 8), 20))
    page = visible[safe_offset : safe_offset + safe_limit]

    header = (
        f"【个人历史对话正文（非教材原文证据）｜《{data.get('name') or safe_id}》"
        f"｜时间：{data.get('last_active') or data.get('created_at') or '未知'}"
        f"｜第 {safe_offset + 1}..{safe_offset + len(page)} / 共 {total} 条】"
    )
    body = [header, ""]
    for _orig_idx, role_label, text in page:
        body.append(f"[{role_label}] {text}")
    return ToolResult(
        ok=True,
        content="\n".join(body),
        data={
            "session_id": safe_id,
            "name": str(data.get("name") or safe_id),
            "offset": safe_offset,
            "returned": len(page),
            "total": total,
            "has_more": safe_offset + len(page) < total,
        },
    )


register_tool(
    name="search_conversations",
    description=(
        "在当前资料库的历史对话记录中检索过去讨论过的推导、提问或思路。"
        "仅作个人历史回顾，绝不能代替 rag_search 作为教材原文证据。"
    ),
    params_schema={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "要回查的主题或关键词。",
            },
            "limit": {
                "type": "integer",
                "description": "最多返回多少段历史对话（默认 6，最大 12）。",
            },
        },
        "required": ["query"],
    },
    func=search_conversations,
)

register_tool(
    name="read_conversation_page",
    description="按偏移分页读取当前资料库中某段历史对话的正文（需先通过 search_conversations 获取 session_id）。",
    params_schema={
        "type": "object",
        "properties": {
            "session_id": {
                "type": "string",
                "description": "目标历史会话 ID。",
            },
            "offset": {
                "type": "integer",
                "description": "起始消息序号（0-based，默认 0）。",
            },
            "limit": {
                "type": "integer",
                "description": "本次读取条数（默认 8，最大 20）。",
            },
        },
        "required": ["session_id"],
    },
    func=read_conversation_page,
)
