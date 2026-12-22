import json
import os

from rag.citations import cite_label, format_search_results, hit_source_id

from .base import ToolResult, register_tool

_config_cache = None


def _load_config() -> dict:
    global _config_cache
    if _config_cache is not None:
        return _config_cache
    try:
        from providers.factory import ProviderFactory
        _config_cache = ProviderFactory.load_config(
            os.getenv("BOBODAN_CONFIG", "config.yaml")
        )
    except Exception:
        _config_cache = {}
    return _config_cache


def rag_search(
    query: str,
    course: str | None = None,
    top_k: int = 5,
    mode: str = "auto",
    document_ids: list[str] | None = None,
    preferred_document_ids: list[str] | None = None,
    workspace: str = ".",
) -> ToolResult:
    """Search the workspace-local knowledge index."""
    try:
        from service.kb_service import KBService
        svc = KBService(workspace)
        config = _load_config()
        result = svc.search(
            query=query,
            course=course,
            top_k=top_k,
            mode=mode,
            document_ids=document_ids,
            preferred_document_ids=preferred_document_ids,
            collection="material",
            config=config,
        )
        if result.get("ok") and result.get("retrieval_mode") == "unavailable":
            # 服务层把「缺索引」改成了 ok + unavailable（HTTP 不再报 400）；对 Agent 来说
            # 它仍是失败而不是「没命中」—— 否则证据门禁会把它当成查过但没有。
            result = {**result, "ok": False, "error": "RAG index not found. Run obsidian_sync first."}
        if not result["ok"]:
            # 审查 F6：失败路径也要带"为什么"，否则界面只有"失败"两个字。
            return ToolResult(
                ok=False,
                content=result["error"],
                data={
                    "results": [],
                    "semantic_available": result.get("semantic_available", False),
                    "semantic_reason": result.get("semantic_reason"),
                    "retrieval_mode": result.get("retrieval_mode"),
                },
            )

        raw_results = result["results"]
        evidence_status = result.get("evidence_status") or ("found" if raw_results else "no_hit")
        evidence_reason = result.get("evidence_reason") or ""
        is_weak_hit = evidence_status == "weak_hit"
        # Weak lexical-only hits under fts_only are not exposed as citable local evidence,
        # preventing misleading citation cards and enforcing LocalEvidencePolicy disclosure.
        results = [] if is_weak_hit else raw_results
        data = {
            "results": results,
            "hit_count": len(results),
            "weak_hit_count": len(raw_results) if is_weak_hit else 0,
            "evidence_status": evidence_status,
            "evidence_reason": evidence_reason,
            "retrieval_mode": result.get("retrieval_mode"),
            "resolved_mode": result.get("resolved_mode"),
            "semantic_available": result.get("semantic_available"),
            # W2 降级可见性：把"为什么是纯文本检索 + 下一步"原样带给模型和界面。
            "semantic_reason": result.get("semantic_reason"),
            "fallback_from": result.get("fallback_from"),
            # P1-22: non-text material cannot be grepped; the count travels with
            # the result so neither the model nor the UI has to guess.
            "grep_unreadable": result.get("grep_unreadable") or 0,
            "grep_unreadable_sources": result.get("grep_unreadable_sources") or [],
        }
        sources = []
        for item in results:
            metadata = item.get("metadata") or {}
            source = str(item.get("source", ""))
            sources.append({
                "source_type": "local",
                "source_id": hit_source_id(item),
                "cite_label": cite_label(hit_source_id(item)),
                "title": str(item.get("title") or metadata.get("title") or source),
                "document_id": item.get("document_id"),
                "chunk_id": item.get("chunk_id"),
                "heading": metadata.get("heading_text") or item.get("heading_text"),
                "page": metadata.get("page_start") or item.get("page_start"),
                "slide": metadata.get("slide_start") or item.get("slide_start"),
                "collection": item.get("collection", "material"),
                "wiki_type": item.get("wiki_type"),
                "excerpt": str(item.get("text") or "")[:300],
            })

        artifacts = [{
            "type": "citation",
            "attribution": {
                "kind": "local",
                "sources": sources,
                "status": "found" if sources else "no_hit",
            },
        }]

        meta_summary: dict = {
            "retrieval_mode": data["retrieval_mode"],
            "resolved_mode": data["resolved_mode"],
            "semantic_available": data["semantic_available"],
            "evidence_status": data["evidence_status"],
            "hit_count": data["hit_count"],
        }
        if data.get("fallback_from"):
            meta_summary["fallback_from"] = data["fallback_from"]
        if data.get("semantic_reason"):
            sr = data["semantic_reason"]
            meta_summary["semantic_reason"] = (
                {"code": sr.get("code"), "title": sr.get("title")}
                if isinstance(sr, dict)
                else sr
            )
        if is_weak_hit:
            meta_summary["weak_hit_count"] = data["weak_hit_count"]
            if data.get("evidence_reason"):
                meta_summary["evidence_reason"] = data["evidence_reason"]
        if data["grep_unreadable"]:
            meta_summary["grep_unreadable"] = data["grep_unreadable"]
            meta_summary["grep_unreadable_sources"] = data["grep_unreadable_sources"]
        meta_line = json.dumps(
            meta_summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )

        if is_weak_hit:
            content = (
                meta_line
                + "\n\n注意：当前处于纯关键词检索模式（fts_only），本地资料库仅出现少量泛词字面重合，"
                "未命中问题中的核心术语，不足以作为直接本地依据。请以「资料库中未找到直接依据，以下为通用知识。」"
                "开头明确声明，不要将无关资料表述为你的本地出处。"
            )
        else:
            content = meta_line + "\n\n" + format_search_results(results)
        unreadable = int(data["grep_unreadable"] or 0)
        if unreadable:
            # P1-22: without this the model reads an empty result as “the material
            # does not say it”, when in fact the PDF was never looked at.
            names = "、".join(str(name) for name in data["grep_unreadable_sources"][:3])
            content += (
                f"\n\n注意：有 {unreadable} 份非文本资料（{names}）无法做原文定位，"
                "它们的正文没有被检索到。不要据此断言资料里没有相关内容。"
            )

        return ToolResult(
            ok=True,
            content=content,
            data=data,
            artifacts=artifacts,
        )
    except Exception as e:
        return ToolResult(ok=False, content=f"Error searching knowledge base: {e}")


register_tool(
    "rag_search",
    "Search course materials and Obsidian notes in the local RAG index. Returns source-grounded snippets. "
    "mode is optional: auto (default), hybrid (vector+FTS5), directory (document routing), directory_grep (exact source lookup).",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query or question"},
            "course": {"type": "string", "description": "Optional exact course filter"},
            "top_k": {"type": "integer", "description": "Maximum number of chunks to return, default 5"},
            "mode": {
                "type": "string",
                "description": "Retrieval mode: auto (default), hybrid, directory, directory_grep",
                "enum": ["auto", "hybrid", "directory", "directory_grep"],
            },
            "document_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional document IDs selected by the user as the active study scope",
            },
            "preferred_document_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional document IDs to rank first while still searching the whole library",
            },
        },
        "required": ["query"],
    },
    rag_search,
)
